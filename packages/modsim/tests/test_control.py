"""The control interface from outside: HTTP requests and a Modbus client."""

from contextlib import contextmanager
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
import uuid

from ports import accepts, os_assigned_port, raise_if_taken, on_free_port, serve
from pymodbus.client import ModbusTcpClient
import pytest
import yaml

from modsim.control import (
    MAX_BODY,
    MAX_CONNECTIONS,
    MAX_HEAD,
    MAX_REASON,
    control_options,
)

SOURCE = Path(__file__).parent / "fixtures/io-module/adam-6024.tm.json"
TOKEN = "test-token-0123456789"
AI0, AI1, AI2, AO0, AO1 = 0, 1, 2, 10, 11
posix_only = pytest.mark.skipif(os.name == "nt", reason="managed commands need POSIX")
BOTH = ["config", pytest.param("up", marks=posix_only)]


def str_id(value):
    """A short name; some bodies are too long for the environment of a process."""
    return str(value)[-24:]


def model():
    """The fixture model with a writable 32-bit point in registers 12 and 13."""
    document = json.loads(SOURCE.read_text(encoding="utf-8"))
    wide = json.loads(json.dumps(document["properties"]["AO0_RAW"]))
    wide["maximum"] = 2**32 - 1
    wide["forms"][0].update(
        {
            "contentType": "application/octet-stream;length=4;signed=false;"
            "byteSeq=BIG_ENDIAN",
            "modv:address": 12,
            "modv:quantity": 2,
            "modv:type": "xsd:unsignedInt",
        }
    )
    document["properties"]["WIDE"] = wide
    outputs = document["modpoll:acquisition"][1]
    outputs["modv:quantity"] = 4
    outputs["modpoll:members"].append("WIDE")
    return document


def simulation(policy):
    return {
        "version": "1",
        "tick": 0.05,
        "initial": {"AI1_RAW": 7, "AO0_RAW": 12, "WIDE": 0x00010002},
        "generators": {
            "AI0_RAW": {"kind": "noise", "minimum": 100, "maximum": 200},
            "AO1_RAW": {"kind": "constant", "value": 5},
        },
        "bindings": {"AI2_RAW": "AO0_RAW"},
        "writePolicy": policy,
    }


def stop(process):
    if process.poll() is None:
        if os.name == "nt":
            # A Windows venv executable can be a redirector with a child.
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                check=True,
                capture_output=True,
            )
        else:
            process.terminate()
    process.wait(timeout=10)


class Simulator:
    def __init__(self, port, control, log):
        self.port, self.control, self.log = port, control, log

    def call(self, method, path, body=None, *, headers=None):
        """The status, the headers and the document of the answer."""
        connection = HTTPConnection("127.0.0.1", self.control, timeout=10)
        try:
            connection.request(
                method,
                path,
                body if body is None or isinstance(body, bytes) else json.dumps(body),
                {"Authorization": f"Bearer {TOKEN}"} if headers is None else headers,
            )
            answer = connection.getresponse()
            payload = answer.read()
        finally:
            connection.close()
        return answer.status, answer.headers, json.loads(payload) if payload else None

    def set(self, values, unit=1):
        status, _, answer = self.call("PATCH", f"/devices/{unit}/points", values)
        assert (status, answer) == (204, None)

    def release(self, name="", unit=1):
        path = f"/devices/{unit}/points" + (f"/{name}" if name else "")
        assert self.call("DELETE", path)[0] == 204

    def points(self, unit=1):
        status, _, answer = self.call("GET", f"/devices/{unit}/points")
        assert status == 200
        return answer

    def raw(self, data):
        """Send bytes as they are; everything the server answers until it closes."""
        with socket.create_connection(("127.0.0.1", self.control), timeout=15) as s:
            s.sendall(data)
            answer = b""
            while part := s.recv(65536):
                answer += part
        return answer

    @contextmanager
    def client(self):
        client = ModbusTcpClient("127.0.0.1", port=self.port, timeout=5)
        assert client.connect()
        try:
            yield client
        finally:
            client.close()

    def read(self, address, count=1, unit=1):
        read = "read_input_registers" if address < 10 else "read_holding_registers"
        with self.client() as client:
            reply = getattr(client, read)(address, count=count, device_id=unit)
        assert not reply.isError(), reply
        return reply.registers[0] if count == 1 else reply.registers

    def write(self, address, *values):
        with self.client() as client:
            return client.write_registers(address, list(values), device_id=1)


def start(
    tmp_path,
    kind="config",
    *,
    policy="hold",
    token=TOKEN,
    control="{}",
    options=(),
    script="",
):
    (tmp_path / "io.tm.json").write_text(json.dumps(model()))
    (tmp_path / "data.json").write_text(json.dumps(simulation(policy)))
    ports = []

    def command(port):
        ports[:] = [os_assigned_port()]
        extra = ["--control", control.format(ports[0]), *options] if control else []
        if script:
            (tmp_path / "behavior.py").write_text(script)
            extra.append("--allow-scripts")
        if kind == "up":
            devices = [
                {
                    "id": f"io-{unit}",
                    "model": "io.tm.json",
                    "parameters": {"UNIT_ID": unit},
                    "data": "data.json",
                }
                for unit in (1, 2)
            ]
            # Each device needs its own identity.
            for item in devices:
                own = model() | {"id": f"urn:modsim:test:{item['id']}"}
                item["model"] = f"{item['id']}.tm.json"
                (tmp_path / item["model"]).write_text(json.dumps(own))
            deployment = {
                "version": 2,
                "name": "test-" + uuid.uuid4().hex[:16],
                "server": {"bind": "127.0.0.1", "port": port},
                "devices": devices,
            }
            (tmp_path / "deployment.yaml").write_text(yaml.safe_dump(deployment))
            return [sys.executable, "-m", "modsim", "up", *extra]
        extra += ["--script", "behavior.py"] if script else []
        extra += ["--config", "io.tm.json", "--unit-id", "1", "--data", "data.json"]
        return [sys.executable, "-m", "modsim", "--port", str(port), *extra]

    log = tmp_path / "server.log"
    process, port = serve(
        command,
        log,
        ready=lambda port: accepts(port) and (not control or accepts(ports[0])),
        timeout=30,
        cwd=tmp_path,
        env=environment(token),
    )
    return process, Simulator(port, ports[0], log)


def environment(token=None):
    env = {k: v for k, v in os.environ.items() if k != "MODSIM_CONTROL_TOKEN"}
    return env | ({"MODSIM_CONTROL_TOKEN": token} if token else {})


@contextmanager
def running(tmp_path, *args, **options):
    process, simulator = start(tmp_path, *args, **options)
    try:
        yield simulator
    finally:
        stop(process)


@pytest.fixture(scope="module", params=BOTH)
def shared(request, tmp_path_factory):
    with running(tmp_path_factory.mktemp(request.param), request.param) as simulator:
        simulator.kind = request.param
        yield simulator


@pytest.fixture
def sim(shared):
    yield shared
    shared.release()


def wait_for(condition):
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline, "condition not reached"
        time.sleep(0.02)


def test_devices_are_listed(sim):
    if sim.kind == "config":
        titles = {1: model()["title"]}
    else:
        titles = {1: "io-1", 2: "io-2"}  # A deployment names its devices.
    status, headers, answer = sim.call("GET", "/devices")
    assert status == 200
    assert headers["Content-Type"] == "application/json"
    assert answer == {
        "devices": [
            {"unitId": u, "title": t, "transport": "tcp", "faults": []}
            for u, t in titles.items()
        ]
    }


def test_read_only_points_are_set_together_and_follow_their_source_again(sim):
    assert sim.read(AI1) == 7
    sim.set({"AI0_RAW": 1000, "AI1_RAW": 1001})
    assert sim.read(AI0, 2) == [1000, 1001]
    assert {"AI0_RAW": 1000, "AI1_RAW": 1001}.items() <= sim.points().items()
    time.sleep(0.2)  # Some ticks of the generator.
    assert sim.read(AI0, 2) == [1000, 1001]
    sim.set({"AI0_RAW": 1002})
    assert sim.read(AI0, 2) == [1002, 1001]
    sim.release("AI0_RAW")
    assert 100 <= sim.read(AI0) <= 200
    first = sim.read(AI0)
    wait_for(lambda: sim.read(AI0) != first)
    assert sim.read(AI1) == 1001
    sim.release()
    assert sim.read(AI1) == 7


def test_points_bound_to_a_set_point_do_not_change(sim):
    before = sim.read(AO0)
    sim.set({"AO0_RAW": 999})
    time.sleep(0.2)
    assert sim.read(AO0) == 999
    assert sim.read(AI2) == before


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ({"AI1_RAW": 1, "AI0_RAW": 70000}, "AI0_RAW: value violates.*70000"),
        ({"AI1_RAW": 1, "AI0_RAW": "x"}, "AI0_RAW: value violates.*'x'"),
        ({"AI1_RAW": 1, "AI0_RAW": True}, "AI0_RAW: value violates.*True"),
        ({"AI1_RAW": 1, "AI0_RAW": None}, "AI0_RAW: value violates.*None"),
        ({"AI1_RAW": 1, "NOPE": 1}, "unknown property NOPE"),
        (b'{"AI1_RAW": 1, "AI0_RAW": 1e999}', "AI0_RAW: value violates.*inf"),
        (b'{"AI1_RAW": 1, "AI0_RAW": NaN}', "AI0_RAW: value violates.*nan"),
        (b'{"AI1_RAW": 1', "not valid JSON"),
        (b'{"AI1_RAW": 1, "AI0_RAW": ' + b"9" * 5000 + b"}", "not valid JSON"),
        (b"[" * 60000, "not valid JSON"),
        (b"\xff", "not valid JSON"),
        (b"", "not valid JSON"),
        ([["AI1_RAW", 1]], "must be an object"),
    ],
    ids=str_id,
)
def test_a_request_with_an_invalid_value_changes_nothing(sim, body, reason):
    sim.set({"AI0_RAW": 1000})
    status, _, answer = sim.call("PATCH", "/devices/1/points", body)
    assert status == 400
    assert re.search(reason, answer["error"])
    assert sim.read(AI0, 2) == [1000, 7]


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        (b"[" * 900 + b"]" * 900, "single value or a flat list"),
        (b'{"a":' * 900 + b"1" + b"}" * 900, "single value or a flat list"),
        (b"[[1]]", "single value or a flat list"),
        (b"[" + b"1," * 30000 + b"1]", "too long"),
        (b'"' + b"x" * 60000 + b'"', "too long"),
    ],
    ids=str_id,
)
def test_nested_and_long_values_are_refused_before_validation(sim, value, reason):
    body = b'{"AI1_RAW": 1, "AI0_RAW": ' + value + b"}"
    status, _, answer = sim.call("PATCH", "/devices/1/points", body)
    assert status == 400
    assert re.fullmatch(f"AI0_RAW: .*{reason}.*", answer["error"])
    assert sim.read(AI1) == 7


@pytest.mark.parametrize("depth", [980, 9000])
def test_any_nesting_depth_is_a_bad_request(sim, depth):
    body = b'{"AI0_RAW": ' + b"[" * depth + b"]" * depth + b"}"
    assert sim.call("PATCH", "/devices/1/points", body)[0] == 400


def test_long_error_texts_are_cut(sim):
    for body in ({"N" * 60000: 1}, b'{"AI0_RAW": ' + b"9" * 4000 + b"}"):
        status, _, answer = sim.call("PATCH", "/devices/1/points", body)
        assert status == 400
        assert len(answer["error"]) <= MAX_REASON
        assert answer["error"].endswith("...")


def test_a_property_given_twice_is_refused(sim):
    body = b'{"AI1_RAW": 1, "AI0_RAW": 2, "AI1_RAW": 3}'
    status, _, answer = sim.call("PATCH", "/devices/1/points", body)
    assert (status, answer["error"]) == (400, "AI1_RAW: given more than once")
    assert sim.read(AI1) == 7


def test_unknown_devices_points_paths_and_methods(sim):
    for method, path, status, reason in [
        ("GET", "/devices/9/points", 404, "Unit ID 9"),
        ("DELETE", "/devices/1/points/NOPE", 404, "unknown property NOPE"),
        ("GET", "/", 404, "no such path"),
        ("GET", "/devices/1/points?x=1", 404, "no such path"),
        ("POST", "/devices/1/points", 405, "GET or PATCH or DELETE"),
        ("GET", "/devices/1/points/AI0_RAW", 405, "DELETE"),
    ]:
        answered, headers, answer = sim.call(method, path)
        if method == "POST":
            assert headers["Allow"] == "GET, PATCH, DELETE"
        assert (answered, reason in answer["error"]) == (status, True), answer


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer"},
        {"Authorization": "Bearer wrong"},
        {"Authorization": f"Bearer {TOKEN}x"},
        {"Authorization": f"Basic {TOKEN}"},
        {"Authorization": "Bearer t\xf6ken"},
        {"X-Token": TOKEN},
    ],
)
def test_without_the_token_nothing_is_told_or_changed(sim, headers):
    for method, path, body in [
        ("PATCH", "/devices/1/points", {"AI1_RAW": 1}),
        ("DELETE", "/devices/1/points", None),
        ("GET", "/devices", None),
        ("OPTIONS", "/devices", None),
        ("GET", "/nothing-here", None),
        ("BREW", "/devices", None),
        ("PATCH", "/devices/1/points", b" " * (MAX_BODY + 1)),
    ]:
        status, answered, answer = sim.call(method, path, body, headers=headers)
        assert status == 401
        assert answered["WWW-Authenticate"] == "Bearer"
        assert list(answer) == ["error"] and TOKEN not in str(answer)
    assert sim.read(AI1) == 7


def test_no_answer_permits_other_web_origins(sim):
    headers = {"Authorization": f"Bearer {TOKEN}", "Origin": "https://example.com"}
    for method in ("GET", "OPTIONS"):
        for sent in (headers, {"Origin": "https://example.com"}):
            _, answered, _ = sim.call(method, "/devices", headers=sent)
            names = [name.lower() for name in answered]
            assert not [n for n in names if n.startswith("access-control")]


def request(*fields, body=b"", line="PATCH /devices/1/points HTTP/1.1"):
    head = "\r\n".join([line, f"Authorization: Bearer {TOKEN}", *fields, "", ""])
    return head.encode() + body


CHANGE = b'{"AI1_RAW": 1}'


@pytest.mark.parametrize(
    ("data", "status"),
    [
        (request(f"Content-Length: {MAX_BODY + 1}", body=b" " * (MAX_BODY + 1)), 413),
        (request("Content-Length: " + "9" * 5000), 413),
        (request(body=CHANGE), 411),
        (request("Transfer-Encoding: chunked", body=b"e\r\n" + CHANGE), 411),
        (request("Transfer-Encoding: chunked", "Content-Length: 14", body=CHANGE), 411),
        (request("Content-Length: -1", body=CHANGE), 400),
        (request("Content-Length: +14", body=CHANGE), 400),
        (request("Content-Length: 14, 14", body=CHANGE), 400),
        (request("Content-Length: 14", "Content-Length: 14", body=CHANGE), 400),
        (request("Content-Length: 5", body=CHANGE), 400),
        (request("Content-Length: 14", body=CHANGE, line="PATCH /devices/1"), 400),
        (request("X: " + "x" * MAX_HEAD, "Content-Length: 14", body=CHANGE), 431),
        (b"x" * (3 * MAX_HEAD), 431),
        (b"\r\n\r\n", 401),
        (request(f"Authorization: Bearer {TOKEN}", "Content-Length: 14"), 401),
    ],
    ids=str_id,
)
def test_malformed_and_oversized_requests_are_refused(sim, data, status):
    answer = sim.raw(data)
    assert answer.startswith(b"HTTP/1.1 %d " % status), answer[:200]
    assert sim.read(AI1) == 7


def test_a_body_of_exactly_the_limit_is_accepted(sim):
    assert sim.raw(
        request(f"Content-Length: {MAX_BODY}", body=CHANGE.ljust(MAX_BODY))
    ).startswith(b"HTTP/1.1 204 ")
    assert sim.read(AI1) == 1


def test_only_one_request_is_read_from_a_connection(sim):
    second = request("Content-Length: 14", body=b'{"AI1_RAW": 2}')
    answer = sim.raw(request("Content-Length: 14", body=CHANGE) + second)
    assert answer.count(b"HTTP/1.1") == 1
    assert sim.read(AI1) == 1


def test_a_client_can_ask_before_it_sends_the_body(sim):
    with socket.create_connection(("127.0.0.1", sim.control), timeout=5) as s:
        s.sendall(request("Content-Length: 14", "Expect: 100-continue"))
        assert s.recv(100) == b"HTTP/1.1 100 Continue\r\n\r\n"
        s.sendall(CHANGE)
        assert s.recv(100).startswith(b"HTTP/1.1 204 ")


def test_a_client_write_replaces_a_set_value(tmp_path):
    with running(tmp_path) as sim:
        # Setting AO0 and then writing it: the client wins, and its value is bound on.
        sim.set({"AO0_RAW": 999, "AI2_RAW": 3})
        assert not sim.write(AO0, 50).isError()
        assert sim.read(AO0) == 50
        assert sim.read(AI2) == 3  # Still set.
        sim.release("AI2_RAW")
        assert sim.read(AI2) == 50
        # Writing one register of a set 32-bit value keeps the other one.
        sim.set({"WIDE": 0x11112222})
        assert not sim.write(13, 0x3333).isError()
        assert sim.read(12, 2) == [0x1111, 0x3333]
        sim.release()
        assert sim.read(12, 2) == [0x1111, 0x3333]
        # A refused write leaves the set value.
        sim.set({"AI1_RAW": 9})
        assert sim.write(AI1, 1).isError()
        assert sim.read(AI1) == 9
        # Release also ends the hold after a client write.
        assert not sim.write(AO1, 80).isError()
        sim.set({"AO1_RAW": 81})
        sim.release("AO1_RAW")
        assert sim.read(AO1) == 5


def test_a_set_value_survives_the_overwrite_policy_and_scripts(tmp_path):
    script = "def tick(device, elapsed, dt):\n    device.set('AI1_RAW', 70)\n"
    with running(tmp_path, policy="overwrite", script=script) as sim:
        sim.set({"AO1_RAW": 60, "AI1_RAW": 61})
        time.sleep(0.2)
        assert (sim.read(AO1), sim.read(AI1)) == (60, 61)
        sim.release()
        assert (sim.read(AO1), sim.read(AI1)) == (5, 70)


@posix_only
def test_devices_of_a_deployment_are_separate_and_reset_ends_set_values(tmp_path):
    with running(tmp_path, "up") as sim:
        sim.set({"AI1_RAW": 1}, unit=2)
        assert (sim.read(AI1, unit=1), sim.read(AI1, unit=2)) == (7, 1)
        command = [sys.executable, "-m", "modsim"]
        options = {"cwd": tmp_path, "env": environment(TOKEN), "timeout": 30}
        subprocess.run([*command, "up", "-d"], check=True, **options)
        assert sim.read(AI1, unit=2) == 1  # An unchanged device keeps its state.
        again = subprocess.run(
            [*command, "up", "-d", "--control", "8080"],
            capture_output=True,
            text=True,
            **options,
        )
        assert again.returncode == 2 and "requires down, then up" in again.stderr
        subprocess.run([*command, "reset", "--device", "io-2"], check=True, **options)
        assert sim.read(AI1, unit=2) == 7


def test_a_silent_client_neither_blocks_others_nor_stays(tmp_path):
    with running(tmp_path) as sim:
        with socket.create_connection(("127.0.0.1", sim.control), timeout=20) as idle:
            idle.sendall(request("Content-Length: 100", body=CHANGE))
            sim.set({"AI0_RAW": 5})
            assert sim.read(AI0) == 5
            assert idle.recv(100).startswith(b"HTTP/1.1 408 ")
        assert sim.read(AI1) == 7


def test_the_number_of_connections_is_limited(tmp_path):
    process, sim = start(tmp_path)
    address = ("127.0.0.1", sim.control)
    clients = []
    try:
        for _ in range(MAX_CONNECTIONS):
            clients.append(socket.create_connection(address, timeout=5))
        with socket.create_connection(address, timeout=2) as surplus:
            try:
                assert surplus.recv(100) == b""
            except ConnectionError:
                pass
        assert sim.read(AI1) == 7
        for client in clients[:2]:
            client.close()

        def answered():
            try:
                return b" 200 " in sim.raw(request(line="GET /devices HTTP/1.1"))
            except ConnectionError:
                return False

        wait_for(answered)
        # Open connections do not delay the end.
        started = time.monotonic()
        stop(process)
        assert time.monotonic() - started < 3
    finally:
        for client in clients:
            client.close()
        stop(process)


def test_another_address_works_with_permission_and_an_own_token(tmp_path):
    options = {"control": "0.0.0.0:{}", "options": ["--control-allow-remote"]}
    with running(tmp_path, **options) as sim:
        sim.set({"AI1_RAW": 1})
        assert sim.read(AI1) == 1


@pytest.mark.parametrize("kind", BOTH)
def test_a_created_token_is_printed_once(tmp_path, kind):
    with running(tmp_path, kind, token=None) as sim:
        wait_for(lambda: "Control token: " in sim.log.read_text())
        (token,) = re.findall(r"^Control token: (\S{43})$", sim.log.read_text(), re.M)
        assert sim.call("GET", "/devices", headers={})[0] == 401
        headers = {"Authorization": f"Bearer {token}"}
        assert sim.call("GET", "/devices", headers=headers)[0] == 200
        assert sim.log.read_text().count(token) == 1


def test_the_output_never_shows_the_token_of_the_user(shared):
    shared.call("GET", "/devices")
    shared.call("GET", "/devices", headers={"Authorization": f"Bearer {TOKEN}x"})
    output = shared.log.read_text()
    assert "Control interface: http://127.0.0.1:" in output
    assert TOKEN not in output and "Control token" not in output


@posix_only
def test_a_detached_start_shows_the_token_but_does_not_log_it(tmp_path):
    process, sim = start(tmp_path, "up", control="")
    stop(process)
    command = [sys.executable, "-m", "modsim"]
    options = {"cwd": tmp_path, "env": environment(), "timeout": 40}

    def up(port):
        spec = yaml.safe_load((tmp_path / "deployment.yaml").read_text())
        spec["server"]["port"] = port
        (tmp_path / "deployment.yaml").write_text(yaml.safe_dump(spec))
        control = os_assigned_port()
        result = subprocess.run(
            [*command, "up", "-d", "--control", str(control)],
            capture_output=True,
            text=True,
            **options,
        )
        if result.returncode:
            log = re.search(r"inspect (\S+\.log)", result.stderr)
            raise_if_taken(Path(log[1]).read_text() if log else result.stderr)
        assert result.returncode == 0, result.stderr
        return result, Simulator(port, control, None)

    result, sim = on_free_port(up)
    try:
        assert json.loads(result.stdout)["running"]
        token = re.search(r"Control token: (\S+)", result.stderr)[1]
        headers = {"Authorization": f"Bearer {token}"}
        assert sim.call("GET", "/devices", headers=headers)[0] == 200
        logs = subprocess.run(
            [*command, "logs"], capture_output=True, text=True, check=True, **options
        ).stdout
        assert "Control interface: " in logs and token not in logs
    finally:
        subprocess.run([*command, "down"], check=True, **options)


def test_without_the_option_there_is_no_control_port(tmp_path):
    with running(tmp_path, control="") as sim:
        assert sim.read(AI1) == 7
        assert not accepts(sim.control)
        output = sim.log.read_text()
        assert "Control" not in output and TOKEN not in output


@pytest.mark.parametrize(
    ("arguments", "token", "reason"),
    [
        (["--control", "8080"], TOKEN, "--control requires --config"),
        (["--config", "m", "--control-allow-remote"], TOKEN, "requires --control"),
        (["--config", "m", "--control", "0.0.0.0:8080"], TOKEN, "allow-remote"),
        (
            ["--config", "m", "--control", "0.0.0.0:8080", "--control-allow-remote"],
            None,
            "needs your own token in MODSIM_CONTROL_TOKEN",
        ),
        pytest.param(
            ["up", "--control", "0.0.0.0:8080"], TOKEN, "allow-remote", marks=posix_only
        ),
    ],
)
def test_refused_options_stop_the_start(tmp_path, arguments, token, reason):
    result = subprocess.run(
        [sys.executable, "-m", "modsim", *arguments],
        cwd=tmp_path,
        env=environment(token),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 2
    assert reason in " ".join(result.stderr.split())
    assert TOKEN not in result.stderr


@pytest.mark.parametrize(
    ("address", "host", "url"),
    [
        ("8080", "127.0.0.1", "http://127.0.0.1:8080"),
        ("localhost:8080", "127.0.0.1", "http://127.0.0.1:8080"),
        ("127.0.0.2:8080", "127.0.0.2", "http://127.0.0.2:8080"),
        ("[::1]:8080", "::1", "http://[::1]:8080"),
    ],
)
def test_loopback_addresses(address, host, url):
    options = control_options(address, False, {})
    assert (options.host, options.url, options.created) == (host, url, True)


@pytest.mark.parametrize(
    "address",
    ["0.0.0.0:80", "[::]:80", "192.168.1.5:80", "example.com:80", "0:80", "127.1:80"],
)
def test_other_addresses_need_permission_and_a_token(address):
    with pytest.raises(ValueError, match="add --control-allow-remote"):
        control_options(address, False, {"MODSIM_CONTROL_TOKEN": TOKEN})
    for environ in ({}, {"MODSIM_CONTROL_TOKEN": ""}):
        with pytest.raises(ValueError, match="needs your own token"):
            control_options(address, True, environ)
    options = control_options(address, True, {"MODSIM_CONTROL_TOKEN": TOKEN})
    assert not options.created and TOKEN not in repr(options)


@pytest.mark.parametrize(
    "address", ["", "x", ":80", "0", "65536", "::1:80", "a:b", "٨"]
)
def test_invalid_addresses(address):
    with pytest.raises(ValueError, match="needs"):
        control_options(address, False, {})


def test_a_token_for_other_computers_has_a_minimum_length():
    short, enough = ({"MODSIM_CONTROL_TOKEN": "a" * n} for n in (15, 16))
    with pytest.raises(ValueError, match="at least 16 characters"):
        control_options("0.0.0.0:80", True, short)
    assert control_options("0.0.0.0:80", True, enough)
    assert control_options("127.0.0.1:80", True, short)


@pytest.mark.parametrize("token", ["two words", "t\xf6ken", "line\n", "="])
def test_tokens_that_no_header_can_carry_are_refused(token):
    with pytest.raises(ValueError, match="may only contain") as error:
        control_options("8080", False, {"MODSIM_CONTROL_TOKEN": token})
    assert token.strip("=\n") not in str(error.value) or token == "="
