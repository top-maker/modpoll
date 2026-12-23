"""Points with modpoll:valueOffset, from modsim to modpoll and back through an exported snapshot."""

from contextlib import contextmanager
import json
import socket
import struct
import threading
from types import SimpleNamespace

from modpoll.modbus_task import Device, ModbusHandler, Point
from modpoll_wot import loads_model
from modsim.codec import Codec
import pytest
from pymodbus.client import ModbusTcpClient

from conftest import MODEL, TRANSPORTS, endpoint_arguments, run_modpoll, simulator

# Name: raw type, struct format, multiplier, offset, raw value, value.
POINTS = {
    "temperature": ("unsignedShort", "H", "0.1", "-100", 1200, 20.0),
    "below": ("unsignedShort", "H", "0.1", "-100", 800, -20.0),
    "whole": ("short", "h", None, "-40", -32768, -32808),
    "u32": ("unsignedInt", "I", "0.1", "-100", 2**32 - 1, 429496629.5),
    "i32": ("int", "i", "0.01", "-273.15", -(2**31), -21475109.63),
    "u64": ("unsignedLong", "Q", None, "-40", 2**64 - 1, 2**64 - 41),
    "i64": ("long", "q", None, "-40", -(2**63), -(2**63) - 40),
    "f32": ("float", "f", None, "-40", 60.5, 20.5),
    "plain": ("unsignedLong", "Q", None, None, 2**64 - 1, 2**64 - 1),
}
PAIRS = [("0.1", "-100"), ("0.1", "-40"), (None, "-40"), ("-0.01", "273.15"), ("3", "7")]


def document(points):
    model = json.loads(MODEL.read_text())
    properties, address = {}, 0
    for name, (raw, fmt, multiplier, offset) in points.items():
        quantity = struct.calcsize(fmt) // 2
        form = {
            "modv:entity": "HoldingRegister",
            "modv:address": address,
            "modv:quantity": quantity,
            "modv:type": f"xsd:{raw}",
        }
        if multiplier is not None:
            form["modpoll:multiplier"] = multiplier
        if offset is not None:
            form["modpoll:valueOffset"] = offset
        properties[name] = {"type": "number", "readOnly": True, "forms": [form]}
        address += quantity
    group = {
        "modv:entity": "HoldingRegister",
        "modv:address": 0,
        "modv:quantity": address,
        "modpoll:members": list(properties),
    }
    return {
        **model,
        "title": "offset",
        "properties": properties,
        "modpoll:acquisition": [group],
    }


@contextmanager
def broker():
    """An MQTT 3.1.1 broker for one client; yields its port and the payloads it receives."""
    payloads = []

    def serve(server):
        connection, _ = server.accept()
        with connection, connection.makefile("rb") as stream:
            while head := stream.read(1):
                length = shift = 0
                while True:
                    byte = stream.read(1)[0]
                    length |= (byte & 0x7F) << shift
                    shift += 7
                    if byte < 0x80:
                        break
                body = stream.read(length)
                if head[0] >> 4 == 1:
                    connection.sendall(b"\x20\x02\x00\x00")
                elif head[0] >> 4 == 3:
                    start = 2 + int.from_bytes(body[:2], "big")
                    payloads.append(body[start:].decode())

    with socket.create_server(("127.0.0.1", 0)) as server:
        thread = threading.Thread(target=serve, args=(server,), daemon=True)
        thread.start()
        yield server.getsockname()[1], payloads
        thread.join(timeout=10)


def registers(port, count):
    client = ModbusTcpClient("127.0.0.1", port=port, timeout=5)
    assert client.connect()
    try:
        reply = client.read_holding_registers(0, count=count, device_id=1)
    finally:
        client.close()
    assert not reply.isError()
    return reply.registers


@pytest.mark.parametrize("transport", TRANSPORTS)
def test_console_mqtt_export_and_replay_agree(tmp_path, transport):
    model, data = tmp_path / "offset.tm.json", tmp_path / "offset.data.json"
    model.write_text(json.dumps(document({n: p[:4] for n, p in POINTS.items()})))
    expected = {name: point[5] for name, point in POINTS.items()}
    data.write_text(json.dumps({"version": "1", "initial": expected}))
    wire = b"".join(struct.pack(">" + p[1], p[4]) for p in POINTS.values())
    words = list(struct.unpack(f">{len(wire) // 2}H", wire))
    snapshot = tmp_path / "snapshot.json"
    with simulator(tmp_path, transport, model=model, data=data) as address:
        if transport == "tcp":
            assert registers(address, len(words)) == words
        with broker() as (port, payloads):
            result = run_modpoll(
                tmp_path,
                [
                    *endpoint_arguments(transport, address),
                    *("--config", str(model), "--export", str(snapshot)),
                    *("--mqtt-host", "127.0.0.1", "--mqtt-port", str(port)),
                    *("--mqtt-version", "3.1.1"),
                ],
            )
    assert result.returncode == 0, result.stdout + result.stderr
    (exported,) = json.loads(snapshot.read_text()).values()
    assert exported == expected
    published = {}
    for payload in payloads:
        published.update(json.loads(payload))
    assert {name: published[name] for name in expected} == expected
    cells = [
        [cell.strip() for cell in line.strip("| ").split("|")]
        for line in result.stdout.splitlines()
        if line.startswith("|")
    ]
    shown = {row[0]: row[1] for row in cells if row[0] in expected}
    assert shown == {name: str(value) for name, value in expected.items()}
    assert shown["temperature"] == "20.0"

    with simulator(tmp_path, "tcp", model=model, data=snapshot) as port:
        assert registers(port, len(words)) == words


@pytest.mark.parametrize("multiplier, offset", PAIRS)
def test_every_16_bit_value_survives_reading_export_and_serving(multiplier, offset):
    shape = ("unsignedShort", "H", multiplier, offset)
    model = loads_model(json.dumps(document({"value": shape})))
    (group,) = model.groups
    (member,) = group.members
    codec = Codec(group, member, {"type": "number"})
    point = Point(
        Device("offset", 1),
        *("value", "0", "uint16", "r", None),
        member.multiplier,
        member.value_offset,
    )
    render = ModbusHandler.render_point
    for raw in range(2**16):
        point.update_value(raw)
        shown = json.loads(json.dumps(render(SimpleNamespace(precision=None), point)))
        assert codec.encode(shown) == [(raw, 0xFFFF)], raw
        assert codec.decode({"holding_register": {0: raw}}) == shown
