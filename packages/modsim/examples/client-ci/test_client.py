"""What a Modbus client sees: reads, writes, changing values and the four faults."""

import time

from pyModbusTCP.constants import MB_EXCEPT_ERR, MB_RECV_ERR, MB_TIMEOUT_ERR
import pytest

VOLTAGE = 0  # input register
SETPOINT = 0  # holding register


@pytest.fixture
def client(simulator):
    client = simulator.client()
    yield client
    client.close()


def inject(simulator, **fault):
    """Make the next request to Unit 1 fail in the given way."""
    simulator.control("PUT", "/devices/1/faults", {"faults": [{**fault, "count": 1}]})


def test_read(client):
    assert client.read_input_registers(VOLTAGE) == [230]
    assert client.read_holding_registers(SETPOINT) == [50]


def test_write(simulator, client):
    assert client.write_single_register(SETPOINT, 75)
    assert client.read_holding_registers(SETPOINT) == [75]
    assert simulator.control("GET", "/devices/1/points")["setpoint"] == 75


def test_value_change(simulator, client):
    # Read-only for Modbus clients, but the test can set it.
    simulator.control("PATCH", "/devices/1/points", {"voltage": 253})
    assert client.read_input_registers(VOLTAGE) == [253]

    simulator.control("DELETE", "/devices/1/points/voltage")
    assert client.read_input_registers(VOLTAGE) == [230]


def test_delayed_answer(simulator, client):
    inject(simulator, kind="delay", seconds=0.5)
    started = time.monotonic()
    assert client.read_input_registers(VOLTAGE) == [230]
    assert time.monotonic() - started >= 0.4


def test_exception_answer(simulator, client):
    inject(simulator, kind="exception", code=6)  # device busy
    assert not client.write_single_register(SETPOINT, 75)
    assert client.last_error == MB_EXCEPT_ERR
    assert client.last_except == 6
    assert client.read_holding_registers(SETPOINT) == [50]  # not written


def test_no_answer(simulator):
    client = simulator.client(timeout=0.5)
    inject(simulator, kind="no-response")
    assert not client.write_single_register(SETPOINT, 75)
    assert client.last_error == MB_TIMEOUT_ERR
    assert client.read_holding_registers(SETPOINT) == [50]  # not written
    client.close()


def test_closed_connection(simulator, client):
    inject(simulator, kind="disconnect")
    assert not client.write_single_register(SETPOINT, 75)
    assert client.last_error == MB_RECV_ERR
    # The next request opens a new connection.
    assert client.read_holding_registers(SETPOINT) == [50]  # not written
