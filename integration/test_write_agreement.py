"""Writes that modpoll permits, compared with the writes that modsim accepts for the same model."""

import asyncio
import json
import logging

from modpoll.config_loader import load_devices
from modpoll.write_access import write_refusal
from modsim.runtime import RuntimeContext
from modsim.utils import get_parser
from modsim.wot import configure
import pytest
from pymodbus.constants import ExcCodes

from conftest import MODEL

# Together the values change every bit from zero that a string of ASCII letters may have.
PATTERNS = (0x4141, 0x2A2A, 0x5454)
TYPES = {"unsignedShort": 1, "unsignedInt": 2, "unsignedLong": 4, "string": 2}


def point(name, kind, address, *, bit=None, read_only=False, count=1, entity=None):
    form = {
        "modv:entity": entity or "HoldingRegister",
        "modv:address": address,
        "modv:quantity": count if entity else TYPES[kind],
        "modv:type": f"xsd:{kind}",
    }
    schema = {"type": "string" if kind == "string" else "integer"}
    if bit is not None:
        form["modpoll:bit"] = bit
        schema = {"type": "boolean"}
    if entity:
        schema = {"type": "boolean"}
        if count > 1:
            schema = {"type": "array", "items": schema}
    if read_only:
        schema["readOnly"] = True
    return name, {**schema, "forms": [form]}


def document(blocks):
    """Blocks are (table, start, quantity, points)."""
    return {
        **json.loads(MODEL.read_text()),
        "title": "access",
        "properties": {
            name: value for *_, points in blocks for name, value in points
        },
        "modpoll:acquisition": [
            {
                "modv:entity": entity,
                "modv:address": start,
                "modv:quantity": quantity,
                "modpoll:members": [name for name, _ in points],
            }
            for entity, start, quantity, points in blocks
        ],
    }


MIXED = document(
    [
        (
            "HoldingRegister",
            10,
            20,
            [
                point("word", "unsignedShort", 10),
                point("fixed", "unsignedShort", 11, read_only=True),
                point("wide", "unsignedInt", 12),
                point("long", "unsignedLong", 14),
                point("text", "string", 18),
                *(point(f"b{bit}", "unsignedShort", 20, bit=bit) for bit in range(16)),
                point("some", "unsignedShort", 21, bit=3),
                point("other", "unsignedShort", 21, bit=4, read_only=True),
                point("whole", "unsignedInt", 23),
                point("part", "unsignedShort", 23),
                point("end", "unsignedShort", 29),
            ],
        ),
        (
            "Coil",
            0,
            10,
            [
                point("coil", "boolean", 0, entity="Coil"),
                point("group", "boolean", 1, count=4, entity="Coil"),
                point("contact", "boolean", 5, read_only=True, entity="Coil"),
            ],
        ),
    ]
)


class Pair:
    """One model in both tools."""

    def __init__(self, model, tmp_path):
        path = tmp_path / "access.tm.json"
        path.write_text(json.dumps(model))
        self.arguments = ["--config", str(path)]
        (self.device,), _ = load_devices(
            str(path), payload=path.read_bytes(), timeout=1
        )

    def permits(self, table, address, count=1):
        return write_refusal(self.device, table, address, count) is None

    def accepts(self, function, address, values):
        """Write to a fresh simulator, whose cells are all zero."""
        args = get_parser().parse_args(self.arguments)
        configure(args)
        result = asyncio.run(
            RuntimeContext([args.runtime]).async_setValues(
                self.device.devid, function, address, values
            )
        )
        assert result is None or isinstance(result, ExcCodes)
        return result is None


@pytest.fixture(autouse=True)
def quiet():
    logging.disable(logging.CRITICAL)
    yield
    logging.disable(logging.NOTSET)


def test_modsim_accepts_every_write_that_modpoll_permits(tmp_path):
    pair = Pair(MIXED, tmp_path)
    permitted = []
    for address in range(8, 32):
        for count in range(1, 33 - address):
            if pair.permits("holding_register", address, count):
                permitted.append((address, count))
                for pattern in PATTERNS:
                    assert pair.accepts(16, address, [pattern] * count), (
                        address,
                        count,
                    )
    assert permitted == [
        *[(10, 1), (12, 2), (12, 6), (12, 8), (12, 9)],
        *[(14, 4), (14, 6), (14, 7), (18, 2), (18, 3)],
        *[(20, 1), (23, 2), (29, 1)],
    ]
    coils = [address for address in range(12) if pair.permits("coil", address)]
    assert coils == [0, 1, 2, 3, 4]
    assert [a for a in range(12) if pair.accepts(5, a, [True])] == coils


def test_modsim_refuses_and_modpoll_permits_a_write_under_a_read_only_alias(tmp_path):
    points = [
        point("word", "unsignedShort", 0),
        point("alias", "unsignedShort", 0, read_only=True),
    ]
    pair = Pair(document([("HoldingRegister", 0, 1, points)]), tmp_path)
    assert pair.permits("holding_register", 0)
    assert not pair.accepts(6, 0, [1])


def test_modsim_accepts_and_modpoll_refuses_a_partly_written_point_or_register(
    tmp_path,
):
    pair = Pair(MIXED, tmp_path)
    assert pair.accepts(6, 12, [1]) and not pair.permits("holding_register", 12)
    only_the_writable_bit = [1 << 3]
    assert pair.accepts(6, 21, only_the_writable_bit)
    assert not pair.permits("holding_register", 21)


def test_modsim_refuses_and_modpoll_permits_a_write_across_two_read_blocks(tmp_path):
    blocks = [
        ("HoldingRegister", 0, 1, [point("first", "unsignedShort", 0)]),
        ("HoldingRegister", 1, 1, [point("second", "unsignedShort", 1)]),
    ]
    pair = Pair(document(blocks), tmp_path)
    assert pair.permits("holding_register", 0, 2)
    assert not pair.accepts(16, 0, [1, 1])
