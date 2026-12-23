"""Faults from outside: the control interface and Modbus clients that do not use pymodbus."""

from contextlib import contextmanager
import re
import signal
import socket
import struct
import subprocess
import sys
import time

from ports import os_assigned_port, wait_until_serving
from pyModbusTCP.client import ModbusClient
import pytest
import serial

from test_control import (
    AI0,
    AI1,
    AO0,
    BOTH,
    TOKEN,
    Simulator,
    posix_only,
    running,
    start,
    stop,
    str_id,
    wait_for,
)
from test_virtual_serial import VALUES, _start

DELAY = {"kind": "delay", "seconds": 0.3}
LONG = {"kind": "delay", "seconds": 60}
BUSY = {"kind": "exception", "code": 6}
SILENT = {"kind": "no-response"}
HANG_UP = {"kind": "disconnect"}


def put(sim, *faults, unit=1):
    status, _, answer = sim.call("PUT", f"/devices/{unit}/faults", {"faults": faults})
    assert (status, answer) == (204, None), answer


def active(sim, unit=1):
    devices = sim.call("GET", "/devices")[2]["devices"]
    return next(d["faults"] for d in devices if d["unitId"] == unit)


@pytest.fixture(scope="module")
def shared(tmp_path_factory):
    with running(tmp_path_factory.mktemp("one")) as simulator:
        yield simulator


@pytest.fixture
def sim(shared):
    yield shared
    assert shared.call("DELETE", "/devices/1/faults")[0] == 204


@pytest.fixture(scope="module")
def two(tmp_path_factory):
    with running(tmp_path_factory.mktemp("two"), "up") as simulator:
        yield simulator


@pytest.fixture
def pair(two):
    yield two
    for unit in (1, 2):
        assert two.call("DELETE", f"/devices/{unit}/faults")[0] == 204


def client(sim, unit=1, timeout=1.0):
    return ModbusClient(
        host="127.0.0.1", port=sim.port, unit_id=unit, timeout=timeout, auto_open=True
    )


class Wire:
    """A TCP connection with requests and answers as bytes."""

    def __init__(self, sim):
        self.socket = socket.create_connection(("127.0.0.1", sim.port), timeout=5)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.socket.close()

    def send(self, *requests):
        """Send (transaction, unit, PDU) requests in one piece."""
        self.socket.sendall(
            b"".join(
                struct.pack(">HHHB", tid, 0, len(pdu) + 1, unit) + pdu
                for tid, unit, pdu in requests
            )
        )

    def take(self, count):
        data = b""
        while len(data) < count:
            part = self.socket.recv(count - len(data))
            assert part, "connection closed"
            data += part
        return data

    def answer(self):
        tid, _, length, unit = struct.unpack(">HHHB", self.take(7))
        return tid, unit, self.take(length - 1)

    def silent(self, seconds=0.2):
        self.socket.settimeout(seconds)
        try:
            with pytest.raises(TimeoutError):
                self.socket.recv(1)
        finally:
            self.socket.settimeout(5)
        return True


def read(address):
    return struct.pack(">BHH", 3 if address >= 10 else 4, address, 1)


def write(address, value):
    return struct.pack(">BHH", 6, address, value)


def value(answer):
    return int.from_bytes(answer[2][2:], "big")


@pytest.mark.parametrize("devices", ["sim", pytest.param("pair", marks=posix_only)])
@pytest.mark.parametrize(
    ("fault", "error", "code"),
    [
        (DELAY, "no error", 0),
        (BUSY, "modbus exception", 6),
        (SILENT, "timeout", 0),
        (HANG_UP, "", 0),
    ],
    ids=lambda item: item["kind"] if isinstance(item, dict) else "",
)
def test_a_fault_ends_with_its_count_and_the_next_request_works(
    request, devices, fault, error, code
):
    sim = request.getfixturevalue(devices)
    modbus = client(sim, timeout=1 if fault is DELAY else 0.3)
    assert modbus.write_single_register(AO0, 12)
    put(sim, fault | {"count": 3})
    delayed = fault is DELAY
    for ask, good in [
        (lambda: modbus.read_input_registers(AI1), [7]),
        (lambda: modbus.write_single_register(AO0, 21), True),
        (lambda: modbus.write_multiple_registers(AO0, [22]), True),
    ]:
        began = time.monotonic()
        result = ask()
        took = time.monotonic() - began
        assert error in modbus.last_error_as_txt.lower()
        assert modbus.last_except == code
        assert result == good if delayed else not result
        assert took >= DELAY["seconds"] if delayed else took < 1
        if fault is HANG_UP:
            assert took < 0.25  # Closed, not timed out.
    assert active(sim) == []
    assert modbus.read_holding_registers(AO0) == [22 if delayed else 12]
    assert modbus.write_single_register(AO0, 13)
    assert modbus.read_holding_registers(AO0) == [13]
    modbus.close()


def test_the_list_shows_what_is_left_and_the_first_match_applies(sim):
    writes = BUSY | {"functionCodes": [6, 16], "count": 2}
    forever = {"kind": "exception", "code": 4, "functionCodes": [6]}
    put(sim, writes, forever)
    assert active(sim) == [writes, forever]
    modbus = client(sim)
    assert modbus.read_input_registers(AI1) == [7]
    assert active(sim) == [writes, forever]
    codes = []
    for left in (1, 0, 0):
        assert not modbus.write_single_register(AO0, 1)
        codes.append(modbus.last_except)
        assert active(sim) == ([writes | {"count": 1}] if left else []) + [forever]
    assert codes == [6, 6, 4]
    put(sim, SILENT)
    assert active(sim) == [SILENT]
    put(sim)
    assert active(sim) == []
    assert modbus.write_single_register(AO0, 1)
    modbus.close()


def test_no_response_leaves_the_connection_open(sim):
    put(sim, SILENT | {"count": 1})
    with Wire(sim) as wire:
        wire.send((1, 1, read(AI1)))
        assert wire.silent()
        wire.send((2, 1, read(AI1)))
        assert wire.answer() == (2, 1, b"\x04\x02\x00\x07")


def test_requests_after_a_delayed_one_keep_their_order(sim):
    put(sim, DELAY | {"functionCodes": [6]})
    with Wire(sim) as wire, Wire(sim) as other:
        wire.send((1, 1, write(AO0, 30)), (2, 1, read(AO0)), (3, 1, write(AO0, 31)))
        wire.send((4, 1, read(AO0)))
        began = time.monotonic()
        other.send((9, 1, read(AO0)))
        assert value(other.answer()) not in (30, 31)
        assert time.monotonic() - began < DELAY["seconds"] / 2
        answers = [wire.answer() for _ in range(4)]
        # The time counts from the arrival of each request, so delays do not add up.
        assert time.monotonic() - began < DELAY["seconds"] * 1.8
    assert [tid for tid, _, _ in answers] == [1, 2, 3, 4]
    assert [value(answers[1]), value(answers[3])] == [30, 31]


@pytest.mark.parametrize("method", ["DELETE", "PUT"])
def test_removing_a_delay_ends_the_waiting(sim, method):
    put(sim, LONG)
    with Wire(sim) as wire:
        wire.send((1, 1, write(AO0, 40)))
        wire.send((2, 1, read(AO0)))
        assert wire.silent()
        body = {"faults": []} if method == "PUT" else None
        assert sim.call(method, "/devices/1/faults", body)[0] == 204
        assert wire.answer()[0] == 1
        assert value(wire.answer()) == 40


def test_a_delayed_write_is_performed_after_its_client_left(sim):
    assert client(sim).write_single_register(AO0, 1)
    put(sim, DELAY | {"count": 1})
    with Wire(sim) as wire:
        wire.send((1, 1, write(AO0, 50)))
        wait_for(lambda: active(sim) == [])
    modbus = client(sim)
    assert modbus.read_holding_registers(AO0) == [1]
    wait_for(lambda: modbus.read_holding_registers(AO0) == [50])
    modbus.close()


def test_part_of_a_request_survives_the_answer_to_the_one_before(sim):
    put(sim, DELAY | {"count": 1})
    with Wire(sim) as wire:
        wire.send((1, 1, read(AI1)))
        second = struct.pack(">HHHB", 2, 0, 6, 1) + read(AI1)
        wire.socket.sendall(second[:5])
        assert wire.answer()[0] == 1
        wire.socket.sendall(second[5:])
        assert wire.answer() == (2, 1, b"\x04\x02\x00\x07")


def test_faults_also_cover_functions_modsim_does_not_know(sim):
    unknown = b"\x64\x01"
    with Wire(sim) as wire:
        wire.send((1, 1, unknown), (2, 1, read(AI1)))
        tid, unit, usual = wire.answer()
        assert (tid, unit, usual[1:]) == (1, 1, b"\x01")
        assert wire.answer()[0] == 2
        put(sim, BUSY | {"functionCodes": [0x64], "count": 1}, SILENT | {"count": 1})
        wire.send((3, 1, unknown), (4, 1, unknown), (5, 1, unknown))
        assert wire.answer() == (3, 1, b"\xe4\x06")
        assert wire.answer() == (5, 1, usual)


def test_unknown_unit_ids_are_answered_as_before(sim):
    put(sim, SILENT)
    with Wire(sim) as wire:
        wire.send((1, 1, read(AI1)), (2, 9, read(AI1)))
        assert wire.answer() == (2, 9, b"\x84\x0b")


@posix_only
@pytest.mark.parametrize("fault", [LONG, BUSY, SILENT, HANG_UP], ids=str)
def test_another_device_is_not_affected(pair, fault):
    put(pair, fault)
    with Wire(pair) as idle, Wire(pair) as first, Wire(pair) as second:
        idle.send((1, 2, read(AI1)))
        idle.answer()
        first.send((1, 1, read(AI1)))
        began = time.monotonic()
        second.send((2, 2, read(AI1)))
        assert second.answer() == (2, 2, b"\x04\x02\x00\x07")
        if fault is HANG_UP:
            assert first.socket.recv(1) == b""
        else:
            # Also on the connection that the client shares between the devices.
            if fault is BUSY:
                assert first.answer() == (1, 1, b"\x84\x06")
            first.send((3, 2, read(AI1)))
            assert first.answer() == (3, 2, b"\x04\x02\x00\x07")
        assert time.monotonic() - began < 1
        idle.send((4, 2, read(AI1)))
        assert idle.answer()[0] == 4
    assert active(pair, 2) == []


@posix_only
def test_a_reset_ends_the_faults(pair):
    put(pair, LONG)
    put(pair, SILENT, unit=2)
    with Wire(pair) as wire:
        wire.send((1, 1, read(AI1)))
        assert wire.silent()
        subprocess.run(
            [sys.executable, "-m", "modsim", "reset", "--device", "io-1"],
            cwd=pair.log.parent,
            check=True,
            timeout=30,
            capture_output=True,
        )
        assert value(wire.answer()) == 7
    assert active(pair) == []
    assert active(pair, 2) == [SILENT]


def fault(**fields):
    return {"faults": [DELAY, fields]}


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (b"{", "not valid JSON"),
        ([DELAY], "must be an object"),
        ({}, "needs the list faults"),
        ({"faults": [], "x": 1}, "unknown field x"),
        ({"faults": DELAY}, "faults: expected a list"),
        ({"faults": [SILENT] * 33}, "faults: .*at most 32"),
        ({"faults": ["delay"]}, r"faults\[0\]: expected an object"),
        (b'{"faults": [{"kind": "delay", "kind": "delay"}]}', "more than once"),
        (fault(), r"faults\[1\]: kind.*delay, exception, no-response"),
        (fault(kind="crash"), r"faults\[1\]: kind"),
        (fault(kind=["delay"]), r"faults\[1\]: kind"),
        (fault(kind="no-response", seconds=1), "unknown field seconds"),
        (fault(kind="delay"), "seconds"),
        (fault(kind="delay", seconds=0), "seconds.*60"),
        (fault(kind="delay", seconds=60.1), "seconds.*60"),
        (fault(kind="delay", seconds="1"), "seconds"),
        (fault(kind="delay", seconds=10**400), "seconds"),
        (fault(kind="delay", seconds=True), "seconds"),
        (b'{"faults": [{"kind": "delay", "seconds": NaN}]}', "seconds"),
        (fault(kind="delay", seconds=1, code=1), "unknown field code"),
        (fault(kind="exception"), "code"),
        (fault(kind="exception", code=0), "code.*1 to 255"),
        (fault(kind="exception", code=256), "code"),
        (fault(kind="exception", code=6.0), "code"),
        (fault(kind="no-response", count=0), "count"),
        (fault(kind="no-response", count=True), "count"),
        (fault(kind="no-response", count=None), "count"),
        (fault(kind="no-response", count=10**7), "count.*1000000"),
        (fault(kind="no-response", functionCodes=3), "functionCodes"),
        (fault(kind="no-response", functionCodes=[]), "functionCodes"),
        (fault(kind="no-response", functionCodes=[3, 128]), "functionCodes.*127"),
        (fault(kind="no-response", functionCodes=[True]), "functionCodes"),
        (fault(kind="no-response", functionCodes=[3] * 128), "functionCodes"),
    ],
    ids=str_id,
)
def test_invalid_faults_are_refused_and_change_nothing(shared, body, reason):
    put(shared, BUSY)
    status, _, answer = shared.call("PUT", "/devices/1/faults", body)
    assert status == 400
    assert re.search(reason, answer["error"])
    assert active(shared) == [BUSY]
    put(shared)


def test_other_methods_devices_and_tokens_are_refused(sim):
    path = "/devices/1/faults"
    assert sim.call("DELETE", "/devices/9/faults")[0] == 404
    status, headers, _ = sim.call("PATCH", path, {"faults": []})
    assert (status, headers["Allow"]) == (405, "PUT, DELETE")
    assert sim.call("PUT", path, {"faults": [SILENT]}, headers={})[0] == 401
    unsized = f"PUT {path} HTTP/1.1\r\nAuthorization: Bearer {TOKEN}\r\n\r\n"
    assert b" 411 " in sim.raw(unsized.encode()).partition(b"\r\n")[0]
    assert active(sim) == []


@posix_only
@pytest.mark.parametrize("kind", BOTH)
def test_stopping_does_not_wait_for_a_delay(tmp_path, kind):
    process, simulator = start(tmp_path, kind)
    try:
        put(simulator, LONG)
        with Wire(simulator) as wire:
            wire.send((1, 1, read(AI1)), (2, 1, read(AI1)))
            assert wire.silent()
            began = time.monotonic()
            process.send_signal(signal.SIGTERM)
            assert process.wait(timeout=10) == 0
            assert time.monotonic() - began < 5
    finally:
        stop(process)
    assert "Traceback" not in simulator.log.read_text()


class Rtu:
    """A small Modbus RTU client on pyserial."""

    def __init__(self, port):
        self.port = serial.Serial(port, 9600, timeout=1)

    @staticmethod
    def crc(frame):
        crc = 0xFFFF
        for byte in frame:
            crc ^= byte
            for _ in range(8):
                crc = (crc >> 1) ^ (0xA001 if crc & 1 else 0)
        return crc.to_bytes(2, "little")

    def send(self, pdu):
        frame = b"\x01" + pdu
        self.port.write(frame + self.crc(frame))

    def answer(self, timeout=1.0):
        """The PDU of the next answer, or None when there is none in time."""
        self.port.timeout = timeout
        head = self.port.read(3)
        if not head:
            return None
        left = 2 if head[1] & 0x80 else 5 if head[1] == 6 else head[2] + 2
        frame = head + self.port.read(left)
        assert frame[-2:] == self.crc(frame[:-2])
        return frame[1:-2]

    def ask(self, pdu, timeout=1.0):
        self.send(pdu)
        return self.answer(timeout)


@contextmanager
def bus(tmp_path, monkeypatch):
    monkeypatch.setenv("MODSIM_CONTROL_TOKEN", TOKEN)
    control = os_assigned_port()
    process, port = _start(tmp_path, "--control", str(control))
    log = tmp_path / "server.log"
    try:
        with log.open() as output:
            wait_until_serving(process, output, control)
        rtu = Rtu(port)
        try:
            yield process, Simulator(None, control, log), rtu
        finally:
            rtu.port.close()
    finally:
        stop(process)


@posix_only
def test_faults_on_a_serial_port(tmp_path, monkeypatch):
    good = b"\x04\x02" + VALUES[0].to_bytes(2, "big")
    with bus(tmp_path, monkeypatch) as (process, sim, rtu):
        assert rtu.ask(read(AI0)) == good
        assert rtu.ask(write(AO0, 1)) == write(AO0, 1)

        put(sim, BUSY | {"count": 1})
        assert rtu.ask(write(AO0, 2)) == b"\x86\x06"
        assert rtu.ask(read(AO0)) == b"\x03\x02\x00\x01"

        put(sim, SILENT | {"count": 1})
        assert rtu.ask(write(AO0, 3), timeout=0.3) is None
        assert rtu.ask(read(AO0)) == b"\x03\x02\x00\x01"

        put(sim, DELAY | {"count": 1})
        began = time.monotonic()
        assert rtu.ask(write(AO0, 4)) == write(AO0, 4)
        assert time.monotonic() - began >= DELAY["seconds"]
        assert rtu.ask(read(AO0)) == b"\x03\x02\x00\x04"

        # A client that does not wait gets the late answer first.
        put(sim, DELAY | {"count": 1})
        assert rtu.ask(read(AI0), timeout=0.1) is None
        assert rtu.ask(read(AO0)) == good
        assert rtu.answer() == b"\x03\x02\x00\x04"

        put(sim, BUSY)
        status, _, answer = sim.call(
            "PUT", "/devices/1/faults", {"faults": [DELAY, HANG_UP]}
        )
        assert status == 400
        assert re.search(r"faults\[1\]: .*no-response", answer["error"])
        assert active(sim) == [BUSY]
        assert sim.call("DELETE", "/devices/1/faults")[0] == 204
        assert rtu.ask(read(AI0)) == good

        put(sim, LONG)
        assert rtu.ask(read(AI0), timeout=0.2) is None
        began = time.monotonic()
        process.send_signal(signal.SIGTERM)
        assert process.wait(timeout=10) == 0
        assert time.monotonic() - began < 5
    assert "Traceback" not in (tmp_path / "server.log").read_text()
