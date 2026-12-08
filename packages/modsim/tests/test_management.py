"""Managed deployment acceptance using independent TCP clients and CLI processes."""

import asyncio
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import uuid

import pytest
import yaml
from modpoll_wot import parse_model, validate_standard
from ports import accepts, on_free_port, os_assigned_port, raise_if_taken, serve
from pymodbus.client import ModbusTcpClient

from modsim.management import RuntimeManager
from modsim.manifest import load_deployment, read_yaml

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "tests/fixtures/io-module/adam-6024.tm.json"


def fixture(tmp_path):
    model = json.loads(SOURCE.read_text())
    model["id"] = "{{THING_ID}}"
    model["title"] = "{{TITLE}}"
    (tmp_path / "io.tm.json").write_text(json.dumps(model))
    (tmp_path / "data.json").write_text(
        json.dumps({"version": "1", "initial": {"AO0_RAW": 12}})
    )
    port = os_assigned_port()
    spec = {
        "version": 2,
        "name": "test-" + uuid.uuid4().hex[:16],
        "server": {"bind": "127.0.0.1", "port": port},
        "devices": [device(1)],
    }
    path = tmp_path / "deployment.yaml"
    write(path, spec)
    return path, spec, port


def device(unit):
    return {
        "id": f"io-{unit}",
        "model": "io.tm.json",
        "parameters": {
            "THING_ID": f"urn:modsim:test:io-{unit}",
            "TITLE": f"I/O {unit}",
            "UNIT_ID": unit,
        },
        "data": "data.json",
    }


def write(path, spec):
    path.write_text(yaml.safe_dump(spec, allow_unicode=True, sort_keys=False))


def cli(path, *args, check=True):
    result = subprocess.run(
        [sys.executable, "-m", "modsim", *args, "--file", str(path)],
        cwd=path.parent,
        env={**os.environ, "PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True,
        text=True,
        timeout=45,
    )
    if check:
        assert result.returncode == 0, result.stderr + result.stdout
    return result


def use_port(path, spec, port):
    """Write ``port`` to the deployment file; the next ``up`` listens on it."""
    spec["server"]["port"] = port
    write(path, spec)


def up_detached(path, spec):
    """Run ``up -d`` on an assigned port, again on a new one when it was taken."""

    def start(port):
        use_port(path, spec, port)
        result = cli(path, "up", "-d", check=False)
        if result.returncode:
            log = re.search(r"inspect (\S+\.log)", result.stderr)
            raise_if_taken(Path(log[1]).read_text() if log else result.stderr)
            pytest.fail(result.stderr + result.stdout)
        return port

    return on_free_port(start)


def up_foreground(path, spec, log_path):
    """Run ``up`` in the foreground on an assigned port until it serves."""

    def command(port):
        use_port(path, spec, port)
        return [sys.executable, "-m", "modsim", "up"]

    def ready(port):
        return json.loads(cli(path, "ps").stdout)["running"] and accepts(port)

    return serve(
        command,
        log_path,
        ready=ready,
        cwd=path.parent,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
    )


def test_yaml_rejects_duplicates_aliases_nonfinite_and_deep_input(tmp_path):
    path = tmp_path / "deployment.yaml"
    for payload, error in [
        ("version: 2\nversion: 2", "duplicate"),
        ("a: &a [1]\nb: *a", "aliases"),
        ("a: .nan", "finite"),
        ("a: " + "[" * 70 + "0" + "]" * 70, "nesting"),
        ("a: 2026-10-29", "JSON-compatible"),
    ]:
        path.write_text(payload)
        with pytest.raises(ValueError, match=error):
            read_yaml(path)


def test_yaml_defaults_and_stable_standard_td(tmp_path):
    path, spec, port = fixture(tmp_path)
    path.write_text(
        "version: 2\nname: lab\nserver:\n  port: " + str(port) + "\ndevices:\n"
        "  - id: io-1\n    model: io.tm.json\n    parameters:\n"
        "      THING_ID: urn:modsim:test:io-1\n      TITLE: 一号设备\n      UNIT_ID: 7\n"
    )
    desired = load_deployment(path)
    instance = desired.instances["io-1"]
    validate_standard(instance.td, kind="td")
    assert parse_model(instance.td).unit_id == 7
    assert instance.td["title"] == "一号设备"
    assert instance.model.endpoint == ("127.0.0.1", port)
    assert instance.td == load_deployment(path).instances["io-1"].td


@pytest.mark.parametrize(
    "change,match",
    [
        ("duplicate-unit", "duplicate"),
        ("duplicate-id", "duplicate"),
        ("duplicate-td", "duplicate"),
        ("unknown-parameter", "unused"),
        ("missing-parameter", "unbound"),
        ("wildcard", "requires parameters.HOST"),
        ("missing-id", "stable TD id"),
    ],
)
def test_invalid_instances_fail_before_start(tmp_path, change, match):
    path, spec, _ = fixture(tmp_path)
    other = device(2)
    if change == "duplicate-unit":
        other["parameters"]["UNIT_ID"] = 1
    elif change == "duplicate-id":
        other["id"] = "io-1"
    elif change == "duplicate-td":
        other["parameters"]["THING_ID"] = "urn:modsim:test:io-1"
    elif change == "unknown-parameter":
        other["parameters"]["TYPO"] = 3
    elif change == "missing-parameter":
        del other["parameters"]["TITLE"]
    elif change == "wildcard":
        spec["server"]["bind"] = "0.0.0.0"
    elif change == "missing-id":
        model = json.loads((tmp_path / "io.tm.json").read_text())
        del model["id"]
        del other["parameters"]["THING_ID"]
        del spec["devices"][0]["parameters"]["THING_ID"]
        (tmp_path / "io.tm.json").write_text(json.dumps(model))
    spec["devices"].append(other)
    write(path, spec)
    with pytest.raises(ValueError, match=match):
        load_deployment(path)


def test_snapshot_reset_reconcile_and_cleanup(tmp_path):
    path, spec, _ = fixture(tmp_path)

    async def exercise():
        manager = RuntimeManager()
        try:
            await manager.apply(load_deployment(path))
            original = manager.devices["io-1"]
            original.set("AO0_RAW", 99)
            await manager.apply(load_deployment(path))
            assert manager.devices["io-1"] is original
            assert original.get("AO0_RAW") == 99
            spec["devices"].append(device(2))
            write(path, spec)
            await manager.apply(load_deployment(path))
            assert manager.devices["io-1"] is original
            retired = manager.tasks["io-2"]
            spec["devices"].pop()
            write(path, spec)
            await manager.apply(load_deployment(path))
            assert retired.done()
            assert 2 not in manager.context.devices
            (tmp_path / "data.json").write_text("invalid on disk")
            await manager.reset("io-1")
            assert manager.devices["io-1"].get("AO0_RAW") == 12
        finally:
            await manager.close()
        assert all(task.done() for task in manager.tasks.values())

    asyncio.run(exercise())


def test_dry_run_never_executes_scripts_and_failures_preserve_live_state(tmp_path):
    path, spec, _ = fixture(tmp_path)
    marker = tmp_path / "executed"
    (tmp_path / "behavior.py").write_text(
        f"from pathlib import Path\nPath({str(marker)!r}).touch()\n"
        "def initialize(device):\n    raise RuntimeError('candidate failed')\n"
    )

    async def exercise():
        manager = RuntimeManager(allow_scripts=True)
        try:
            await manager.apply(load_deployment(path))
            original = manager.devices["io-1"]
            spec["devices"][0]["script"] = "behavior.py"
            write(path, spec)
            desired = load_deployment(path)
            plan = await manager.apply(desired, dry_run=True)
            assert plan["replaced"] == ["io-1"]
            assert not marker.exists()
            with pytest.raises(RuntimeError, match="candidate failed"):
                await manager.apply(desired)
            assert manager.devices["io-1"] is original
            assert manager.context.devices[1] is original
        finally:
            await manager.close()

    asyncio.run(exercise())


@pytest.mark.integration
def test_cli_live_add_remove_replace_export_reset_and_rollback(tmp_path):
    path, spec, _ = fixture(tmp_path)
    port = up_detached(path, spec)
    client = ModbusTcpClient("127.0.0.1", port=port, timeout=1, retries=0)
    try:
        first_pid = json.loads(cli(path, "ps").stdout)["pid"]
        assert client.connect()
        assert not client.write_register(10, 99, device_id=1).isError()
        cli(path, "up", "-d")
        assert client.read_holding_registers(10, device_id=1).registers == [99]
        spec["devices"].append(device(2))
        write(path, spec)
        cli(path, "up", "--dry-run")
        assert client.read_holding_registers(10, device_id=2).isError()
        cli(path, "up", "-d")
        assert client.read_holding_registers(10, device_id=2).registers == [12]
        assert client.read_holding_registers(10, device_id=1).registers == [99]
        # Invalid update cannot retire either live instance.
        spec["devices"][1]["parameters"]["UNIT_ID"] = 1
        write(path, spec)
        assert cli(path, "up", "-d", check=False).returncode == 2
        assert client.read_holding_registers(10, device_id=2).registers == [12]
        spec["devices"].pop()
        write(path, spec)
        cli(path, "up", "-d")
        assert client.read_holding_registers(10, device_id=2).isError()
        assert client.read_holding_registers(10, device_id=1).registers == [99]
        cli(path, "reset", "--device", "io-1")
        assert client.read_holding_registers(10, device_id=1).registers == [12]
        # Export the applied version while on-disk parameters have drifted.
        spec["devices"][0]["parameters"]["TITLE"] = "Changed offline"
        write(path, spec)
        live, offline = tmp_path / "live.json", tmp_path / "offline.json"
        cli(path, "export", "--running", "--device", "io-1", "-o", str(live))
        cli(path, "export", "--device", "io-1", "-o", str(offline))
        assert json.loads(live.read_text())["title"] == "I/O 1"
        assert json.loads(offline.read_text())["title"] == "Changed offline"
        assert not client.write_register(10, 77, device_id=1).isError()
        cli(path, "up", "-d")
        assert client.read_holding_registers(10, device_id=1).registers == [12]
        assert json.loads(cli(path, "ps").stdout)["pid"] == first_pid
        # Listener changes explicitly require down/up.
        spec["server"]["port"] = port + 1 if port < 65535 else port - 1
        write(path, spec)
        assert "run down" in cli(path, "up", "-d", check=False).stderr
        # Same-name deployments cannot take control from another file.
        conflict = tmp_path / "other.yaml"
        write(conflict, spec)
        assert "different file" in cli(conflict, "up", "-d", check=False).stderr
        spec["server"]["port"] = port
        spec["devices"] = []
        write(path, spec)
        cli(path, "up", "-d")
        assert client.read_holding_registers(10, device_id=1).isError()
        spec["devices"] = [device(1)]
        write(path, spec)
        cli(path, "up", "-d")
        assert client.read_holding_registers(10, device_id=1).registers == [12]
        assert cli(path, "logs").stdout
    finally:
        client.close()
        cli(path, "down")
    assert json.loads(cli(path, "ps").stdout)["running"] is False
    cli(path, "down")
    with socket.socket() as check:
        # Match server reuse semantics: TIME_WAIT is not a live listener.
        check.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        check.bind(("127.0.0.1", port))


def test_offline_export_requires_no_process_and_does_not_run_behavior(tmp_path):
    path, spec, _ = fixture(tmp_path)
    (tmp_path / "fail.py").write_text("raise RuntimeError('must not execute')")
    spec["devices"][0]["script"] = "fail.py"
    write(path, spec)
    output = tmp_path / "tds"
    cli(path, "export", "--output-dir", str(output))
    td = json.loads((output / "io-1.td.json").read_text())
    validate_standard(td, kind="td")
    assert parse_model(td).unit_id == 1


def test_reset_uses_pristine_script_parameters(tmp_path):
    path, spec, _ = fixture(tmp_path)
    (tmp_path / "behavior.py").write_text(
        "def initialize(device):\n"
        "    device.parameters['counter'] += 1\n"
        "    device.set('AO0_RAW', device.parameters['counter'])\n"
    )
    spec["devices"][0]["script"] = "behavior.py"
    spec["devices"][0]["scriptParameters"] = {"counter": 0}
    write(path, spec)

    async def exercise():
        manager = RuntimeManager(allow_scripts=True)
        try:
            await manager.apply(load_deployment(path))
            assert manager.devices["io-1"].get("AO0_RAW") == 1
            await manager.reset("io-1")
            assert manager.devices["io-1"].get("AO0_RAW") == 1
        finally:
            await manager.close()

    asyncio.run(exercise())


def test_managed_behavior_failure_isolated_and_not_revived_by_unchanged_up(tmp_path):
    path, spec, _ = fixture(tmp_path)
    (tmp_path / "fail.py").write_text(
        "def tick(device, elapsed, dt):\n"
        "    if elapsed > 0:\n"
        "        raise RuntimeError('failed device')\n"
    )
    (tmp_path / "fail.json").write_text(json.dumps({"version": "1", "tick": 0.001}))
    spec["devices"][0]["data"] = "fail.json"
    spec["devices"][0]["script"] = "fail.py"
    spec["devices"].append(device(2))
    write(path, spec)

    async def exercise():
        manager = RuntimeManager(allow_scripts=True)
        try:
            await manager.apply(load_deployment(path))
            await asyncio.wait_for(manager.tasks["io-1"], 2)
            assert 1 not in manager.context.devices
            assert 2 in manager.context.devices
            assert manager.status()["devices"][0]["state"] == "failed"
            original = manager.tasks["io-1"]
            await manager.apply(load_deployment(path))
            assert 1 not in manager.context.devices
            assert manager.tasks["io-1"] is original
            await manager.reset("io-1")
            assert manager.tasks["io-1"] is not original
        finally:
            await manager.close()

    asyncio.run(exercise())


def test_export_does_not_require_data_files(tmp_path):
    path, spec, _ = fixture(tmp_path)
    (tmp_path / "data.json").unlink()
    output = tmp_path / "instance.td.json"
    cli(path, "export", "--device", "io-1", "-o", str(output))
    assert parse_model(json.loads(output.read_text())).unit_id == 1


@pytest.mark.integration
def test_default_file_foreground_signal_cleanup(tmp_path):
    path, spec, _ = fixture(tmp_path)
    process, port = up_foreground(path, spec, tmp_path / "foreground.log")
    process.terminate()
    process.wait(timeout=10)
    assert process.returncode == 0
    assert json.loads(cli(path, "ps").stdout)["running"] is False
    with socket.socket() as check:
        # Match server reuse semantics: TIME_WAIT is not a live listener.
        check.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        check.bind(("127.0.0.1", port))


@pytest.mark.integration
def test_attached_up_and_follow_logs_detach_without_stopping(tmp_path):
    import signal
    import time

    path, spec, _ = fixture(tmp_path)
    up_detached(path, spec)
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    try:
        for command in (["up"], ["logs", "-f"], ["logs", "--follow"]):
            with (tmp_path / "output.log").open("w+") as output:
                process = subprocess.Popen(
                    [sys.executable, "-m", "modsim", *command, "--file", str(path)],
                    cwd=tmp_path,
                    env=env,
                    stdout=output,
                    stderr=output,
                )
                try:
                    deadline = time.monotonic() + 10
                    while time.monotonic() < deadline:
                        output.flush()
                        if (tmp_path / "output.log").stat().st_size:
                            break
                        assert process.poll() is None
                        time.sleep(0.05)
                    else:
                        pytest.fail("attached command did not print logs")
                    assert process.poll() is None
                finally:
                    process.send_signal(signal.SIGINT)
                    process.wait(timeout=5)
                assert json.loads(cli(path, "ps").stdout)["running"] is True
    finally:
        cli(path, "down")


def test_apply_builds_devices_off_the_event_loop(tmp_path, monkeypatch):
    import threading

    path, _, _ = fixture(tmp_path)
    desired = load_deployment(path)
    instance_type = type(desired.instances["io-1"])
    original = instance_type.build
    threads = []

    def build(self, *args, **kwargs):
        threads.append(threading.current_thread())
        return original(self, *args, **kwargs)

    monkeypatch.setattr(instance_type, "build", build)

    async def exercise():
        manager = RuntimeManager()
        try:
            await manager.apply(desired)
        finally:
            await manager.close()

    asyncio.run(exercise())
    assert threads and all(t is not threading.main_thread() for t in threads)


def test_idle_management_connection_does_not_block_other_commands(tmp_path):
    import time

    from modsim.management import paths

    path, spec, _ = fixture(tmp_path)
    process, _ = up_foreground(path, spec, tmp_path / "foreground.log")
    try:
        with socket.socket(socket.AF_UNIX) as idle:
            idle.connect(str(paths(spec["name"])[0]))
            started = time.monotonic()
            assert json.loads(cli(path, "ps").stdout)["running"]
            # The server drops an idle client after 5 seconds.
            assert time.monotonic() - started < 3
    finally:
        process.terminate()
        process.wait(timeout=10)
