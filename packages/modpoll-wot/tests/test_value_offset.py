"""modpoll:valueOffset: the shared raw values and results, both directions, and the exports."""

from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path

from hypothesis import given, strategies as st
import pytest

from modpoll_wot import (
    AcquisitionError,
    DataError,
    exact_value,
    export_td,
    instantiate,
    loads_model,
    project_point_table,
    scaled_raw,
    scaled_value,
)
from test_rejections import MODEL, patched

FIXTURES = Path(__file__).parent / "fixtures"
RESULTS = json.loads((FIXTURES / "value-offset.values.json").read_bytes())["vectors"]
FIELD = "modpoll:valueOffset"
PAIRS = [("0.1", "-100"), (None, "-40"), ("0.1", "-40"), ("-0.01", "273.15"), ("3", "7")]


def with_offset(name, offset):
    path = f"/properties/{name}/forms/0/{FIELD}"
    return patched(MODEL, [{"op": "add", "path": path, "value": offset}])


def member(document, name):
    model = loads_model(json.dumps(document))
    return next(m for group in model.groups for m in group.members if m.property == name)


@pytest.mark.parametrize("vector", RESULTS, ids=lambda v: f"{v['type']}-{v['multiplier']}-{v['offset']}")
def test_shared_results(vector):
    multiplier, offset = vector["multiplier"], vector["offset"]
    for raw, result in vector["values"]:
        if vector["type"] in ("xsd:float", "xsd:double"):
            assert exact_value(float(raw), multiplier, offset) == float(result)
            continue
        raw = int(raw)
        assert exact_value(raw, multiplier, offset) == Decimal(result)
        value = scaled_value(raw, multiplier, offset)
        assert value == (float(result) if "." in result else type(value)(result))
        # Several raw values can share one double or, with a zero multiplier, one value.
        assert scaled_value(scaled_raw(value, multiplier, offset), multiplier, offset) == value


@pytest.mark.parametrize("multiplier, offset", PAIRS)
def test_every_16_bit_value_survives_both_directions(multiplier, offset):
    for raw in range(-(2**15), 2**16):
        value = scaled_value(raw, multiplier, offset)
        exact = Fraction(raw) * Fraction(multiplier or 1) + Fraction(offset)
        assert value == (int(exact) if exact.denominator == 1 else float(exact))
        assert scaled_raw(value, multiplier, offset) == raw


@given(
    raw=st.integers(-(2**63), 2**64 - 1),
    multiplier=st.sampled_from([None, "1", "3", "0.1", "0.5", "0.001", "-0.7", "1e-9"]),
    offset=st.sampled_from(["-40", "0.5", "-273.15", "1e15", "123456789012345", "1e-6"]),
)
def test_a_64_bit_value_maps_to_a_raw_value_that_reads_the_same(raw, multiplier, offset):
    value = scaled_value(raw, multiplier, offset)
    back = scaled_raw(value, multiplier, offset)
    assert scaled_value(back, multiplier, offset) == value
    if isinstance(value, int):
        assert back == raw


@pytest.mark.parametrize(
    "value, multiplier, offset",
    [(20.05, "0.1", "-100"), (0.5, None, "-40"), (21, "0", "20"), (float(2**62), "3", "-40")],
)
def test_a_value_between_two_register_steps_is_refused(value, multiplier, offset):
    with pytest.raises(DataError, match="offset"):
        scaled_raw(value, multiplier, offset)


@given(raw=st.integers(-(2**63), 2**64 - 1))
def test_an_integer_without_multiplier_and_offset_is_unchanged(raw):
    assert scaled_raw(raw) == raw == exact_value(raw)


def test_the_member_and_the_point_table_show_the_offset():
    document = with_offset("i16_scaled", "-1e-7")
    assert member(document, "i16_scaled").value_offset == Decimal("-1e-7")
    rows = {r["property"]: r for r in project_point_table(json.dumps(document).encode())}
    assert rows["i16_scaled"]["value_offset"] == "-0.0000001"
    assert rows["u32_be"]["value_offset"] is None


def test_an_offset_of_zero_is_no_offset():
    assert member(with_offset("i16_scaled", "-0.0"), "i16_scaled").value_offset is None


@pytest.mark.parametrize("offset", ["-40", "0"])
def test_the_node_wot_export_names_the_point_and_the_field(offset):
    document = with_offset("u32_be", offset)
    with pytest.raises(AcquisitionError, match=r"u32_be \(modpoll:valueOffset\)"):
        export_td(document, host="device.example", target="node-wot-0.9.2")


def test_the_project_export_keeps_the_offset():
    exported = export_td(with_offset("u32_be", "-40"), host="device.example")
    assert exported["properties"]["u32_be"]["forms"][0][FIELD] == "-40"
    assert instantiate(exported)


def test_the_fingerprint_files_from_before_the_offset_are_unchanged():
    expected = {
        "modsim": "d10ba6d0e310ec3698d526b751f72136e1973b4560007c6d9d489fdec95799ab",
        "conformance": "5def4615dee72033b3199459f4540b9535353272822ab9d6a1915b81fec18270",
        "edge-cases": "093219055294dc138af85b3e41b8b93ad0ed76da9221e72462f2ca8c2a599edf",
    }
    assert {
        name: sha256((FIXTURES / f"{name}.fingerprints.json").read_bytes()).hexdigest()
        for name in expected
    } == expected
