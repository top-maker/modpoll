"""Start one modsim process for each test, with its own free ports and control token."""

from http.client import HTTPConnection
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time

from pyModbusTCP.client import ModbusClient
import pytest

HERE = Path(__file__).parent


def free_port():
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        return reservation.getsockname()[1]


class Simulator:
    def __init__(self, port, control_port, token):
        self.port, self.control_port, self.token = port, control_port, token

    def client(self, timeout=2.0):
        """A Modbus client of your choice goes here."""
        return ModbusClient(
            host="127.0.0.1", port=self.port, unit_id=1, timeout=timeout, auto_open=True
        )

    def control(self, method, path, body=None):
        """Send a request to the control interface and return the decoded answer."""
        connection = HTTPConnection("127.0.0.1", self.control_port, timeout=10)
        try:
            connection.request(
                method,
                path,
                None if body is None else json.dumps(body),
                {"Authorization": f"Bearer {self.token}"},
            )
            answer = connection.getresponse()
            payload = answer.read()
        finally:
            connection.close()
        assert answer.status < 300, (answer.status, payload)
        return json.loads(payload) if payload else None

    def ready(self):
        try:
            self.control("GET", "/devices")
        except OSError:
            return False
        client = self.client()
        try:
            return client.read_holding_registers(0) is not None
        finally:
            client.close()


def stop(process):
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def start(log_path):
    """Start modsim and wait until it answers. Try other ports if one was taken."""
    token = secrets.token_hex(16)
    for _ in range(3):
        port, control_port = free_port(), free_port()
        command = [sys.executable, "-m", "modsim"]
        command += ["--config", str(HERE / "device.tm.json")]
        command += ["--data", str(HERE / "device.data.json")]
        command += ["--port", str(port), "--control", str(control_port)]
        with log_path.open("w") as log:
            process = subprocess.Popen(
                command,
                stdout=log,
                stderr=log,
                env={**os.environ, "MODSIM_CONTROL_TOKEN": token},
            )
        simulator = Simulator(port, control_port, token)
        deadline = time.monotonic() + 10
        try:
            while process.poll() is None and time.monotonic() < deadline:
                if simulator.ready():
                    return process, simulator
                time.sleep(0.05)
        except BaseException:
            stop(process)
            raise
        exited = process.poll() is not None
        stop(process)
        if not exited:
            break  # It runs but does not answer; other ports will not help.
    pytest.fail(f"modsim did not start:\n{log_path.read_text()}")


@pytest.fixture
def simulator(tmp_path):
    process, running = start(tmp_path / "modsim.log")
    try:
        yield running
    finally:
        stop(process)
