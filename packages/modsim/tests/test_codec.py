"""Independent wire vectors and atomic property/Modbus write semantics."""

import asyncio
import json
from pathlib import Path
import struct

import pytest
from modpoll_wot import NAMESPACE, PROFILE_VERSION, scaled_value

from pymodbus.constants import ExcCodes

from modsim.runtime import RuntimeContext
from modsim.utils import get_parser
from modsim.wot import configure

CONTEXT = [
    "https://www.w3.org/2022/wot/td/v1.1",
    {
        "modpoll": NAMESPACE,
        "modv": "https://www.w3.org/2019/wot/modbus",
        "xsd": "http://www.w3.org/2001/XMLSchema#",
    },
]


def prop(
    raw="unsignedInt",
    quantity=2,
    kind="integer",
    address=0,
    entity="HoldingRegister",
    **extra,
):
    value = {
        "type": kind,
        "forms": [
            {
                "modv:entity": entity,
                "modv:address": address,
                "modv:quantity": quantity,
                "modv:type": "xsd:" + raw,
            }
        ],
    }
    if kind == "array":
        value["items"] = {"type": "boolean"}
    if entity in ("InputRegister", "DiscreteInput"):
        value["readOnly"] = True
    value.update(extra)
    return value


def configure_properties(tmp_path, properties, initial=None):
    groups = {}
    for name, value in properties.items():
        form = value["forms"][0]
        key = form["modv:entity"]
        groups.setdefault(key, []).append((name, form))
    acquisition = []
    for entity, forms in groups.items():
        start = min(form["modv:address"] for _, form in forms)
        end = max(form["modv:address"] + form["modv:quantity"] for _, form in forms)
        acquisition.append(
            {
                "modv:entity": entity,
                "modv:address": start,
                "modv:quantity": end - start,
                "modpoll:members": [name for name, _ in forms],
            }
        )
    document = {
        "@context": CONTEXT,
        "@type": "tm:ThingModel",
        "title": "codec-fixture",
        "modpoll:version": PROFILE_VERSION,
        "properties": properties,
        "modpoll:acquisition": acquisition,
    }
    path = tmp_path / "codec.tm.json"
    path.write_text(json.dumps(document))
    arguments = ["--config", str(path), "--unit-id", "1"]
    for name, value in (initial or {}).items():
        arguments.extend(["--initial", name + "=" + json.dumps(value)])
    args = get_parser().parse_args(arguments)
    configure(args)
    return args.runtime


@pytest.mark.parametrize(
    "order,words",
    [
        ("BE_BE", [0x1234, 0x5678]),
        ("LE_BE", [0x3412, 0x7856]),
        ("BE_LE", [0x5678, 0x1234]),
        ("LE_LE", [0x7856, 0x3412]),
    ],
)
def test_four_orders_independent_uint32_vector(tmp_path, order, words):
    mapping = prop()
    mapping["forms"][0].update(
        {
            "modv:mostSignificantByte": order.startswith("BE"),
            "modv:mostSignificantWord": order.endswith("BE"),
        }
    )
    instance = configure_properties(tmp_path, {"value": mapping}, {"value": 0x12345678})
    assert list(instance.cells["holding_register"].values()) == words
    assert instance.get("value") == 0x12345678


@pytest.mark.parametrize(
    "raw,quantity,kind,value,words",
    [
        ("short", 1, "integer", -12345, [0xCFC7]),
        ("int", 2, "integer", -12345678, [0xFF43, 0x9EB2]),
        (
            "unsignedLong",
            4,
            "integer",
            0x0123456789ABCDEF,
            [0x0123, 0x4567, 0x89AB, 0xCDEF],
        ),
        ("long", 4, "integer", -2, [0xFFFF, 0xFFFF, 0xFFFF, 0xFFFE]),
        ("float", 2, "number", -12.5, [0xC148, 0]),
        ("double", 4, "number", -12.5, [0xC029, 0, 0, 0]),
        ("boolean", 1, "boolean", True, [1]),
    ],
)
def test_numeric_wire_vectors(tmp_path, raw, quantity, kind, value, words):
    instance = configure_properties(
        tmp_path, {"value": prop(raw, quantity, kind)}, {"value": value}
    )
    assert list(instance.cells["holding_register"].values()) == words
    assert instance.get("value") == value


def test_float16_layout(tmp_path):
    half = prop("hexBinary", 1, "number")
    half["forms"][0]["modpoll:codec"] = "float16"
    instance = configure_properties(tmp_path, {"value": half}, {"value": 1.5})
    assert instance.cells["holding_register"][0] == 0x3E00


@pytest.mark.parametrize(
    "order,words",
    [
        ("BE_BE", [0xE4B8, 0xAD00]),
        ("LE_BE", [0xB8E4, 0x00AD]),
        ("BE_LE", [0xAD00, 0xE4B8]),
        ("LE_LE", [0x00AD, 0xB8E4]),
    ],
)
def test_utf8_odd_byte_capacity_and_order(tmp_path, order, words):
    mapping = prop("string", 2, "string")
    mapping["forms"][0].update(
        {
            "modpoll:byteLength": 3,
            "modv:mostSignificantByte": order.startswith("BE"),
            "modv:mostSignificantWord": order.endswith("BE"),
        }
    )
    instance = configure_properties(tmp_path, {"value": mapping}, {"value": "中"})
    assert list(instance.cells["holding_register"].values()) == words
    assert instance.get("value") == "中"
    with pytest.raises(ValueError):
        instance.set("value", "中文")
    assert instance.get("value") == "中"


def test_boolean_physical_array_and_legacy_msb_numeric_packing(tmp_path):
    array = prop("boolean", 5, "array", entity="Coil")
    values = [True, False, True, True, False]
    instance = configure_properties(tmp_path, {"value": array}, {"value": values})
    assert list(instance.cells["coil"].values()) == values
    assert instance.get("value") == values
    numeric = prop("unsignedShort", 16, "integer", entity="Coil")
    numeric["forms"][0]["modpoll:bitPacking"] = "legacy-msb"
    instance = configure_properties(tmp_path, {"value": numeric}, {"value": 0x1234})
    assert list(instance.cells["coil"].values()) == [
        bool(int(v)) for v in "0001001000110100"
    ]
    assert instance.get("value") == 0x1234


def test_exact_inverse_multiplier_negative_and_zero(tmp_path):
    mapping = prop("short", 1, "number")
    mapping["forms"][0]["modpoll:multiplier"] = -0.1
    instance = configure_properties(tmp_path, {"value": mapping}, {"value": 12.3})
    assert instance.cells["holding_register"][0] == 0xFF85
    assert instance.get("value") == 12.3
    with pytest.raises(ValueError, match="integer multiple"):
        instance.set("value", 12.35)
    assert instance.get("value") == 12.3
    mapping["forms"][0]["modpoll:multiplier"] = 0
    instance = configure_properties(tmp_path, {"value": mapping})
    assert instance.get("value") == 0
    with pytest.raises(ValueError, match="zero multiplier"):
        instance.set("value", 1)


def test_uint64_initial_constraints_without_enumeration_or_float_loss(tmp_path):
    highest = (1 << 64) - 1
    mapping = prop(
        "unsignedLong", 4, "integer", minimum=highest - 2, maximum=highest, multipleOf=3
    )
    instance = configure_properties(tmp_path, {"value": mapping})
    assert instance.get("value") == highest
    assert list(instance.cells["holding_register"].values()) == [65535] * 4


def test_masks_preserve_neighbors_and_detect_alias_conflicts(tmp_path):
    flags = {}
    for name, bit in [("a", 0), ("b", 1)]:
        mapping = prop("unsignedShort", 1, "boolean")
        mapping["forms"][0]["modpoll:bit"] = bit
        flags[name] = mapping
    flags["word"] = prop("unsignedShort", 1)
    instance = configure_properties(tmp_path, flags, {"word": 0x8000})
    instance.set_many({"a": True, "b": True})
    assert instance.get("word") == 0x8003
    instance.set("a", False)
    assert instance.get("word") == 0x8002
    with pytest.raises(ValueError, match="alias"):
        instance.set_many({"word": 0, "b": True})
    assert instance.get("word") == 0x8002


def test_readonly_bits_and_writeonly_property(tmp_path):
    a = prop("unsignedShort", 1, "boolean", readOnly=True)
    a["forms"][0]["modpoll:bit"] = 0
    b = prop("unsignedShort", 1, "boolean")
    b["forms"][0]["modpoll:bit"] = 1
    instance = configure_properties(tmp_path, {"a": a, "b": b})
    context = RuntimeContext([instance])
    assert asyncio.run(context.async_setValues(1, 6, 0, [2])) is None
    assert asyncio.run(context.async_setValues(1, 6, 0, [3])) == ExcCodes.ILLEGAL_VALUE
    assert instance.get("a") is False
    assert instance.get("b") is True
    instance = configure_properties(tmp_path, {"value": prop(writeOnly=True)})
    context = RuntimeContext([instance])
    assert not isinstance(asyncio.run(context.async_getValues(1, 3, 0, 2)), list)
    assert asyncio.run(context.async_setValues(1, 16, 0, [0x1234, 0x5678])) is None
    assert instance.get("value") == 0x12345678


def test_client_write_holds_only_writable_properties(tmp_path):
    a = prop("unsignedShort", 1, "boolean", readOnly=True)
    a["forms"][0]["modpoll:bit"] = 0
    b = prop("unsignedShort", 1, "boolean")
    b["forms"][0]["modpoll:bit"] = 1
    instance = configure_properties(tmp_path, {"a": a, "b": b})
    instance.generators = {"a": {"kind": "constant", "value": True}}
    context = RuntimeContext([instance])
    assert asyncio.run(context.async_setValues(1, 6, 0, [2])) is None
    assert instance.held == {"b"}
    instance.advance(0, 1)
    assert instance.get("a") is True
    assert instance.get("b") is True


def test_partial_float_write_validates_full_span_and_rolls_back(tmp_path):
    instance = configure_properties(
        tmp_path, {"value": prop("float", 2, "number", maximum=1.5)}, {"value": 1.5}
    )
    context = RuntimeContext([instance])
    assert asyncio.run(context.async_setValues(1, 6, 1, [1])) == ExcCodes.ILLEGAL_VALUE
    assert instance.get("value") == 1.5
    assert asyncio.run(context.async_setValues(1, 6, 0, [0x3F80])) is None
    assert instance.get("value") == 1.0
    assert instance.held == {"value"}
    assert (
        asyncio.run(context.async_setValues(1, 6, 0, [0x7F80]))
        == ExcCodes.ILLEGAL_VALUE
    )
    assert instance.get("value") == 1.0


def test_internal_alias_constraints_and_failed_batch_rollback(tmp_path):
    word = prop("unsignedShort", 1, maximum=1)
    bit = prop("unsignedShort", 1, "boolean")
    bit["forms"][0]["modpoll:bit"] = 1
    instance = configure_properties(tmp_path, {"word": word, "flag": bit})
    with pytest.raises(ValueError):
        instance.set("flag", True)
    assert instance.get("word") == 0


def test_register_write_with_an_unconfigured_bit_changes_nothing(tmp_path):
    flags = {}
    for name, address, bit in (("low", 0, 0), ("high", 0, 15), ("next", 1, 8)):
        flags[name] = prop("unsignedShort", 1, "boolean", address=address)
        flags[name]["forms"][0]["modpoll:bit"] = bit
    instance = configure_properties(tmp_path, flags)
    context = RuntimeContext([instance])
    assert asyncio.run(context.async_setValues(1, 16, 0, [0x8001, 0])) is None
    assert [instance.get(name) for name in flags] == [True, True, False]
    assert (
        asyncio.run(context.async_setValues(1, 16, 0, [0, 1])) == ExcCodes.ILLEGAL_VALUE
    )
    assert instance.cells["holding_register"] == {0: 0x8001, 1: 0}


@pytest.mark.integration
def test_tcp_wide_values_partial_writes_and_writeonly(tmp_path):
    import os
    import sys

    from ports import serve
    from pymodbus.client import ModbusTcpClient

    properties = {
        "u32": prop(address=0),
        "u64": prop("unsignedLong", 4, address=2),
        "f32": prop("float", 2, "number", address=6, maximum=1.5),
        "f64": prop("double", 4, "number", address=8),
        "text": prop("string", 3, "string", address=12),
        "secret": prop("unsignedShort", 1, address=15, writeOnly=True),
        "flags": prop("boolean", 8, "array", entity="Coil"),
        "hidden_flag": prop(
            "boolean", 1, "boolean", entity="Coil", address=8, writeOnly=True
        ),
    }
    initial = {
        "u32": 0x12345678,
        "u64": 0x0123456789ABCDEF,
        "f32": 1.5,
        "f64": -12.5,
        "text": "abc",
        "secret": 7,
        "flags": [True, False] * 4,
    }
    configure_properties(tmp_path, properties, initial)
    data_path = tmp_path / "initial.data.json"
    data_path.write_text(json.dumps({"version": "1", "initial": initial}))
    root = Path(__file__).resolve().parents[1]
    process, port = serve(
        lambda port: [
            sys.executable,
            "-m",
            "modsim",
            "--config",
            str(tmp_path / "codec.tm.json"),
            "--data",
            str(data_path),
            "--port",
            str(port),
            "--unit-id",
            "1",
        ],
        tmp_path / "server.log",
        timeout=8,
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(root)},
    )
    client = ModbusTcpClient("127.0.0.1", port=port, timeout=0.5, retries=0)
    try:
        assert client.connect()
        expected = [
            0x1234,
            0x5678,
            0x0123,
            0x4567,
            0x89AB,
            0xCDEF,
            0x3FC0,
            0,
            0xC029,
            0,
            0,
            0,
            0x6162,
            0x6300,
            0,
        ]
        assert (
            client.read_holding_registers(0, count=15, device_id=1).registers
            == expected
        )
        assert client.read_holding_registers(15, device_id=1).isError()
        assert not client.write_register(15, 9, device_id=1).isError()
        assert not client.write_coil(8, True, device_id=1).isError()
        assert client.read_coils(8, count=1, device_id=1).isError()
        assert client.read_coils(0, count=8, device_id=1).bits[:8] == initial["flags"]
        assert not client.write_coils(0, [False] * 8, device_id=1).isError()
        assert client.read_coils(0, count=8, device_id=1).bits[:8] == [False] * 8
        assert client.write_register(7, 1, device_id=1).isError()
        assert client.read_holding_registers(6, count=2, device_id=1).registers == [
            0x3FC0,
            0,
        ]
        assert not client.write_register(6, 0x3F80, device_id=1).isError()
        assert client.read_holding_registers(6, count=2, device_id=1).registers == [
            0x3F80,
            0,
        ]
        assert not client.write_registers(
            2, [0xFEDC, 0xBA98, 0x7654, 0x3210], device_id=1
        ).isError()
        assert client.read_holding_registers(2, count=4, device_id=1).registers == [
            0xFEDC,
            0xBA98,
            0x7654,
            0x3210,
        ]
        assert client.write_registers(12, [0xFFFF, 0, 0], device_id=1).isError()
        assert client.read_holding_registers(12, count=3, device_id=1).registers == [
            0x6162,
            0x6300,
            0,
        ]
    finally:
        client.close()
        process.terminate()
        process.wait(timeout=5)
    assert process.returncode == 0


@pytest.mark.parametrize(
    "constraints", [{"exclusiveMinimum": 0}, {"exclusiveMaximum": 0}]
)
def test_float_initial_respects_exclusive_zero_bounds(tmp_path, constraints):
    instance = configure_properties(
        tmp_path, {"value": prop("float", 2, "number", **constraints)}
    )
    value = instance.get("value")
    assert value > 0 if "exclusiveMinimum" in constraints else value < 0


def test_float_rounding_reports_wire_value_and_rejects_unrepresentable_const(tmp_path):
    instance = configure_properties(
        tmp_path, {"value": prop("float", 2, "number")}, {"value": 0.1}
    )
    assert instance.cells["holding_register"] == {0: 0x3DCC, 1: 0xCCCD}
    assert instance.get("value") == 0.10000000149011612
    with pytest.raises(ValueError):
        configure_properties(tmp_path, {"value": prop("float", 2, "number", const=0.1)})


def test_impossible_string_length_is_rejected_without_large_allocation(tmp_path):
    with pytest.raises(ValueError):
        configure_properties(
            tmp_path, {"value": prop("string", 2, "string", minLength=10**9)}
        )


@pytest.mark.parametrize("raw,quantity", [("float", 2), ("double", 4)])
def test_float_initial_multipleof_intersects_declared_bounds(tmp_path, raw, quantity):
    instance = configure_properties(
        tmp_path,
        {
            "value": prop(
                raw, quantity, "number", minimum=100, maximum=200, multipleOf=7
            )
        },
    )
    assert instance.get("value") == 105


def test_bound_target_keeps_a_client_write_under_hold_and_follows_under_overwrite(
    tmp_path,
):
    source = prop("unsignedShort", 1, address=0)
    target = prop("unsignedShort", 1, address=1)
    for policy, expected in (("hold", 999), ("overwrite", 10)):
        instance = configure_properties(
            tmp_path, {"src": source, "tgt": target}, {"src": 10}
        )
        instance.bindings = {"tgt": "src"}
        instance.write_policy = policy
        instance.apply_bindings()
        context = RuntimeContext([instance])
        assert asyncio.run(context.async_setValues(1, 6, 1, [999])) is None
        instance.advance(0, 1)
        assert instance.get("src") == 10
        assert instance.get("tgt") == expected, policy


def test_rejected_write_restores_only_touched_cells_in_place(tmp_path):
    flag = prop("unsignedShort", 1, address=0)
    other = prop("unsignedShort", 1, address=1)
    instance = configure_properties(tmp_path, {"a": flag, "b": other}, {"a": 1, "b": 2})
    cells = instance.cells
    context = RuntimeContext([instance])

    def fail(name, *args):
        if name == "on_write":
            instance.set("b", 77)
            raise ValueError("script refused")

    instance.hook = fail
    assert asyncio.run(context.async_setValues(1, 6, 0, [5])) == ExcCodes.ILLEGAL_VALUE
    assert instance.get("a") == 1 and instance.get("b") == 2
    assert instance.cells is cells
    assert instance.journal is None


def bit_prop():
    value = prop("unsignedShort", 1, "boolean")
    value["forms"][0]["modpoll:bit"] = 0
    return value


@pytest.mark.parametrize(
    "properties, name, value, match",
    [
        ({"v": prop("unsignedShort", 1)}, "v", "text", "violates|expected"),
        ({"v": prop("unsignedShort", 1)}, "v", True, "violates|expected"),
        ({"v": prop("unsignedShort", 1)}, "v", 70000, "violates|cannot be encoded"),
        ({"v": prop("float", 2, "number")}, "v", float("nan"), "violates|non-finite"),
        ({"v": bit_prop()}, "v", 1, "violates"),
        ({"v": bit_prop()}, "v", "yes", "violates"),
    ],
)
def test_encoder_rejects_wrong_types_without_touching_the_register(
    tmp_path, properties, name, value, match
):
    instance = configure_properties(tmp_path, properties)
    before = instance.get(name)
    with pytest.raises(ValueError, match=match):
        instance.set(name, value)
    assert instance.get(name) == before


def test_script_hooks_must_be_synchronous(tmp_path):
    from types import SimpleNamespace

    instance = configure_properties(tmp_path, {"v": prop("unsignedShort", 1)})

    async def coroutine_hook(device, *args):
        return None

    instance.script = SimpleNamespace(on_write=coroutine_hook)
    with pytest.raises(ValueError, match="synchronous"):
        instance.hook("on_write", {})
    instance.script = SimpleNamespace(on_write=lambda device, *args: asyncio.sleep(0))
    with pytest.raises(ValueError, match="synchronous"):
        instance.hook("on_write", {})
    instance.script = SimpleNamespace(on_write=lambda device, *args: object())
    assert instance.hook("on_write", {}) is None


def test_async_hook_is_rejected_when_the_script_loads(tmp_path):
    instance = configure_properties(tmp_path, {"v": prop("unsignedShort", 1)})
    script = tmp_path / "behavior.py"
    script.write_text("async def tick(device, elapsed, dt):\n    pass\n")
    with pytest.raises(ValueError, match="must be a synchronous function"):
        instance.load_script(str(script))


def offset_mapping(raw, quantity, kind, offset, multiplier=None, **schema):
    mapping = prop(raw, quantity, kind, **schema)
    mapping["forms"][0]["modpoll:valueOffset"] = offset
    if multiplier is not None:
        mapping["forms"][0]["modpoll:multiplier"] = multiplier
    return mapping


def test_an_offset_is_subtracted_before_the_multiplier(tmp_path):
    mapping = offset_mapping("unsignedShort", 1, "number", "-100", "0.1")
    instance = configure_properties(tmp_path, {"value": mapping}, {"value": 20.0})
    assert instance.cells["holding_register"][0] == 1200
    assert instance.get("value") == 20
    with pytest.raises(ValueError, match="offset"):
        instance.set("value", 20.05)
    with pytest.raises(ValueError, match="cannot be encoded"):
        instance.set("value", -100.1)


@pytest.mark.parametrize("multiplier, offset", [("0.1", "-100"), (None, "-40")])
@pytest.mark.parametrize("raw, bits", [("unsignedLong", 64), ("long", 64), ("int", 32)])
def test_the_values_at_the_limits_of_an_integer_with_an_offset_are_served(
    tmp_path, multiplier, offset, raw, bits
):
    signed = not raw.startswith("unsigned")
    low = -(1 << (bits - 1)) if signed else 0
    high = (1 << (bits - signed)) - 1
    mapping = offset_mapping(raw, bits // 16, "number", offset, multiplier)
    instance = configure_properties(tmp_path, {"value": mapping})
    codec = instance.codecs["value"]
    for limit in (low, high):
        value = scaled_value(limit, multiplier, offset)
        served = codec.raw_integer(value)
        assert low <= served <= high
        assert scaled_value(served, multiplier, offset) == value
        assert served == limit or (bits == 64 and multiplier is not None)
        instance.set("value", value)


@pytest.mark.parametrize(
    "schema, expected",
    [
        ({"minimum": 10, "maximum": 20}, 10),
        ({"minimum": 9.95, "multipleOf": 0.5}, 10),
        ({"exclusiveMaximum": -99.5}, -100),
        ({"const": 20}, 20),
    ],
)
def test_constraints_apply_after_the_offset(tmp_path, schema, expected):
    mapping = offset_mapping("unsignedShort", 1, "number", "-100", "0.1", **schema)
    instance = configure_properties(tmp_path, {"value": mapping})
    assert instance.get("value") == expected


def test_a_multiple_that_the_offset_never_reaches_is_refused(tmp_path):
    mapping = offset_mapping("short", 1, "number", "0.5", minimum=1, multipleOf=2)
    with pytest.raises(ValueError, match="no schema-valid"):
        configure_properties(tmp_path, {"value": mapping})


def test_a_zero_multiplier_with_an_offset_only_represents_the_offset(tmp_path):
    for raw, quantity in (("short", 1), ("float", 2)):
        mapping = offset_mapping(raw, quantity, "number", "20", "0", minimum=1)
        instance = configure_properties(tmp_path, {"value": mapping})
        assert instance.get("value") == 20
        with pytest.raises(ValueError, match="only represents the offset 20"):
            instance.set("value", 2)


def test_a_float_register_with_an_offset(tmp_path):
    mapping = offset_mapping("float", 2, "number", "-40", minimum=5)
    instance = configure_properties(tmp_path, {"value": mapping})
    assert instance.get("value") >= 5
    instance.set("value", 20.5)
    cells = instance.cells["holding_register"]
    assert struct.pack(">HH", cells[0], cells[1]) == struct.pack(">f", 60.5)
