"""Which write commands stay inside the points declared writable, for both formats."""

import json

import pytest

from modpoll.config_loader import load_devices
from modpoll.write_access import writable_points, write_refusal

from .wot_helpers import meter_model, raw_form

OUTSIDE = "is not part of a writable point"
BITS = "only some bits"
PART = "writes only a part of the writable point"


def csv_device(*rows, poll="poll,holding_register,10,20,BE_BE"):
    text = "\n".join(["device,meter,1,,", poll, *rows])
    (device,), _ = load_devices("meter.csv", payload=text.encode(), timeout=1)
    return device


def tm_device(*points, start=10, count=20, entity="HoldingRegister"):
    """Points are (name, type, address, read-only, fields of the Form)."""
    model = meter_model(start=start, count=count)
    model["properties"] = {}
    for name, dtype, address, read_only, extra in points:
        extra = dict(extra)
        form = raw_form(
            dtype,
            address,
            entity=entity,
            bit=extra.pop("bit", None),
        )
        if entity == "Coil":
            form["modv:type"] = "xsd:boolean"
            form.pop("modpoll:codec", None)
        form.update(extra)
        kind = "boolean" if dtype == "bool" else "integer"
        if form["modv:quantity"] > 1 and entity == "Coil":
            schema = {"type": "array", "items": {"type": "boolean"}}
        else:
            schema = {"type": "string" if dtype.startswith("string") else kind}
        if read_only:
            schema["readOnly"] = True
        model["properties"][name] = {**schema, "forms": [form]}
    group = model["modpoll:acquisition"][0]
    group["modv:entity"] = entity
    group["modpoll:members"] = list(model["properties"])
    (device,), _ = load_devices(
        "meter.json", payload=json.dumps(model).encode(), timeout=1
    )
    return device


def check(device, address, count, expected, table="holding_register"):
    reason = write_refusal(device, table, address, count)
    if expected is None:
        assert reason is None
    else:
        assert reason is not None and expected in reason


def registers(kind):
    if kind == "csv":
        return csv_device(
            "ref,one,10,uint16,rw",
            "ref,wide,11,uint32,w",
            "ref,fixed,13,uint16,r",
            "ref,blank,14,uint16,",
            "ref,text,15,string3,rw",
            "ref,alias,10,uint16,r",
            "ref,wide_alias,10,uint32,r",
            "ref,over,17,uint32,rw",
            "ref,part,17,uint16,rw",
        )
    return tm_device(
        ("one", "uint16", 10, False, {}),
        ("wide", "uint32", 11, False, {}),
        ("fixed", "uint16", 13, True, {}),
        ("blank", "uint16", 14, True, {}),
        ("text", "string3", 15, False, {}),
        ("alias", "uint16", 10, True, {}),
        ("wide_alias", "uint32", 10, True, {}),
        ("over", "uint32", 17, False, {}),
        ("part", "uint16", 17, False, {}),
    )


@pytest.mark.parametrize("kind", ["csv", "tm"])
@pytest.mark.parametrize(
    "address, count, expected",
    [
        (10, 1, None),  # read-only aliases over it do not matter
        (11, 2, None),
        (10, 3, None),  # two whole points
        (11, 1, PART),
        (12, 1, PART),
        (10, 2, PART),
        (12, 2, OUTSIDE),
        (13, 1, OUTSIDE),
        (14, 1, OUTSIDE),
        (15, 2, None),
        (16, 1, PART),
        (17, 1, PART),  # also with a shorter writable point over it
        (17, 2, None),
        (15, 4, None),
        (10, 5, OUTSIDE),
        (9, 2, OUTSIDE),
        (18, 2, OUTSIDE),
        (19, 1, OUTSIDE),  # polled, but without a point
        (65535, 1, OUTSIDE),
    ],
)
def test_registers(kind, address, count, expected):
    device = registers(kind)
    check(device, address, count, expected)
    check(device, address, 1, OUTSIDE, table="coil")
    assert len(writable_points(device)) == 5


@pytest.mark.parametrize("kind", ["csv", "tm"])
def test_a_register_with_only_some_writable_bits_is_refused(kind):
    def device(bits, *more):
        if kind == "csv":
            rows = [f"ref,b{b},10:{b},bool,{'rw' if w else 'r'}" for b, w in bits]
            return csv_device(*rows, *(f"ref,{n},10,uint16,rw" for n in more))
        return tm_device(
            *((f"b{b}", "bool", 10, not w, {"bit": b}) for b, w in bits),
            *((name, "uint16", 10, False, {}) for name in more),
        )

    check(device([(3, True)]), 10, 1, BITS)
    check(device([(b, b != 7) for b in range(16)]), 10, 1, BITS)
    check(device([(b, True) for b in range(16)]), 10, 1, None)
    check(device([(3, True)], "word"), 10, 1, None)
    check(device([(3, False)]), 10, 1, OUTSIDE)


def test_bits_are_compared_in_the_byte_order_of_the_wire():
    # Bit 0 of a little-endian register is wire bit 8: with bits 0-7 of a big-endian
    # view of the same register it leaves bits 0-7 of the wire without an owner.
    low = [f"ref,b{bit},10:{bit},bool,rw" for bit in range(8)]
    text = ["device,meter,1,,", "poll,holding_register,10,1,LE_BE", *low]

    def device(order):
        second = [f"poll,holding_register,10,1,{order}"]
        second += [f"ref,c{bit},10:{bit},bool,rw" for bit in range(8)]
        payload = "\n".join(text + second).encode()
        (result,), _ = load_devices("meter.csv", payload=payload, timeout=1)
        return result

    check(device("BE_BE"), 10, 1, None)
    check(device("LE_BE"), 10, 1, BITS)

    order = {"modv:mostSignificantByte": False}
    mixed = [(f"l{b}", "bool", 10, False, {"bit": b, **order}) for b in range(8)]
    big = [(f"b{b}", "bool", 10, False, {"bit": b}) for b in range(8)]
    check(tm_device(*mixed, *big), 10, 1, None)
    check(tm_device(*mixed), 10, 1, BITS)


@pytest.mark.parametrize(
    "dtype, expected", [("bool", BITS), ("bool8", BITS), ("bool16", None)]
)
def test_csv_bit_lists_own_only_the_bits_they_read(dtype, expected):
    device = csv_device(f"ref,flags,10,{dtype},rw")
    check(device, 10, 1, expected)
    check(device, 11, 1, OUTSIDE)


@pytest.mark.parametrize(
    "address, allowed",
    [(99, False), (100, False), (107, False), (108, True), (115, True)]
    + [(116, False), (124, True), (129, True), (130, False), (101, False)],
)
def test_csv_coil_addresses_count_groups_of_eight_from_the_block(address, allowed):
    device = csv_device(
        "ref,first,100,bool,r",
        "ref,second,101,bool,rw",
        "ref,last,103,bool,rw",  # only six of its eight coils are polled
        "ref,both,100,bool16,r",
        poll="poll,coil,100,30,BE_BE",
    )
    check(device, address, 1, None if allowed else OUTSIDE, table="coil")
    check(device, address, 1, OUTSIDE)


def test_thing_model_coil_addresses_are_physical():
    device = tm_device(
        ("one", "bool", 100, False, {}),
        ("many", "bool", 101, False, {"modv:quantity": 3}),
        ("fixed", "bool", 104, True, {}),
        ("alias", "bool", 100, True, {}),
        start=100,
        entity="Coil",
    )
    for address in range(99, 106):
        expected = None if 100 <= address <= 103 else OUTSIDE
        check(device, address, 1, expected, table="coil")


def test_overlapping_blocks_and_input_tables():
    device = csv_device(
        "ref,holding,10,uint16,r",
        "poll,input_register,10,4,BE_BE",
        "ref,input,10,uint16,rw",
        "poll,discrete_input,10,8,BE_BE",
        "ref,contact,10,bool,rw",
        "poll,holding_register,8,4,BE_BE",
        "ref,again,11,uint16,rw",
        "poll,coil,0,8,BE_BE",
        "ref,low,0,bool,rw",
        "poll,coil,4,16,BE_BE",
        "ref,high,5,bool,rw",
    )
    assert [p.name for p in writable_points(device)] == ["again", "low", "high"]
    check(device, 10, 1, OUTSIDE)
    check(device, 11, 1, None)
    allowed = [a for a in range(24) if write_refusal(device, "coil", a) is None]
    assert allowed == [*range(8), *range(12, 20)]


@pytest.mark.parametrize(
    "row",
    [
        "ref,bad,10,uint16,write",
        "ref,bad,10,uint16, rw",
        "ref,bad,29,uint32,rw",
        "ref,bad,10,uint8,rw",
        "ref,bad,ten,uint16,rw",
        "ref,bad,10,uint16,rw,,x",
        "ref,good,10,uint16,rw",
        "ref,bad,10",
        "poll,holding_register,10,200,BE_BE\nref,bad,10,uint16,rw",
        "device,meter two,0,,\nref,bad,10,uint16,rw",
    ],
)
def test_ignored_csv_rows_make_nothing_writable(row):
    device = csv_device("ref,good,12,uint16,r", row)
    assert writable_points(device) == []
    check(device, 10, 1, OUTSIDE)


def test_a_reason_says_how_to_declare_the_point():
    device = registers("csv")
    assert "fifth column" in write_refusal(device, "holding_register", 13)
    assert "readOnly" in write_refusal(device, "holding_register", 13)
    assert "wide" in write_refusal(device, "holding_register", 11)
    assert "11-12" in write_refusal(device, "holding_register", 11)
    bits = csv_device("ref,flag,10:3,bool,rw")
    assert "covers the whole register" in write_refusal(bits, "holding_register", 10)
