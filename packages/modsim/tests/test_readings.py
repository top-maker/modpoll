"""Typical values of tagged points, and which other values they give way to."""

from argparse import Namespace
import asyncio
import json
from pathlib import Path

import pytest
from reading_rules import Readings
from test_codec import CONTEXT, prop

from modpoll_wot import PROFILE_VERSION
from modsim.deployment import apply_data
from modsim.runtime import RuntimeContext
from modsim.wot import configure

ROOT = Path(__file__).resolve().parents[3]
WORDS = {"float": 2, "double": 4, "unsignedInt": 2, "int": 2, "long": 4}
PHASE_METER = {
    f"{kind}/l{n}{end}": spec
    for n in (1, 2, 3)
    for kind, end, spec in (("voltage", "-n", "V"), ("current", "", "A"))
}
POWER_METER = PHASE_METER | {
    "power-factor/total": None,
    "active-power/total": "kW",
    "active-energy/import/total": "kWh",
}


def meter(readings, multipliers=None, raw="float", **extra):
    """A document with one point for each reading, named after it."""
    properties, address = {}, 0
    for reading, spec in readings.items():
        unit, codec, more = spec if isinstance(spec, tuple) else (spec, raw, {})
        kind = "boolean" if codec == "boolean" else "number"
        entity = "DiscreteInput" if codec == "boolean" else "InputRegister"
        words = WORDS.get(codec, 1)
        point = prop(codec, words, kind, address, entity, **extra | more)
        point["@type"] = f"modpoll:reading/{reading}"
        if unit is not None:
            point["unit"] = unit
        if multiplier := (multipliers or {}).get(reading):
            point["forms"][0]["modpoll:multiplier"] = multiplier
        properties[reading] = point
        address += words
    return document(properties)


def document(properties):
    acquisition = [
        {
            "modv:entity": p["forms"][0]["modv:entity"],
            "modv:address": p["forms"][0]["modv:address"],
            "modv:quantity": p["forms"][0]["modv:quantity"],
            "modpoll:members": [name],
        }
        for name, p in properties.items()
    ]
    return {
        "@context": CONTEXT,
        "@type": "tm:ThingModel",
        "title": "meter",
        "modpoll:version": PROFILE_VERSION,
        "properties": properties,
        "modpoll:acquisition": acquisition,
    }


@pytest.fixture
def simulate(tmp_path):
    def run(model, data=None, initial=(), script=None):
        path = tmp_path / "meter.tm.json"
        path.write_text(json.dumps(model))
        if script:
            (tmp_path / "behavior.py").write_text(script)
        args = Namespace(
            config=str(path),
            unit_id=1,
            param=[],
            initial=[f"{n}={json.dumps(v)}" for n, v in dict(initial).items()],
            data=None,
            data_spec={"version": "1", **(data or {})},
            script=str(tmp_path / "behavior.py") if script else None,
            allow_scripts=True,
        )
        configure(args)
        apply_data(args)
        args.runtime.origins = args.model_initialization["origins"]
        return args.runtime

    return run


def shown(device):
    return {name: device.visible(name) for name in device.codecs}


def check(model, device):
    Readings(model, shown(device)).check()
    return shown(device)


def test_a_meter_agrees_without_data_and_its_energy_follows_the_power(simulate):
    model = meter(POWER_METER | {"active-energy/export/total": "MWh"})
    device = simulate(model)
    first = check(model, device)
    assert first["voltage/l1-n"] == 230
    assert first["active-power/total"] == pytest.approx(3.256, abs=0.001)
    device.advance(7200, 7200)
    later = check(model, device)
    rise = later["active-energy/import/total"] - first["active-energy/import/total"]
    assert rise == pytest.approx(2 * first["active-power/total"], abs=0.002)
    assert later["active-energy/export/total"] == first["active-energy/export/total"]
    assert set(device.origins.values()) == {"reading tag"}


ALL = {
    **{
        f"voltage/{v}": "kV"
        for v in ("l1-n", "l2-n", "l3-n", "l1-l2", "l2-l3", "l3-l1")
    },
    **{f"current/l{n}": "A" for n in (1, 2, 3)},
    **{
        f"{kind}/{end}": unit
        for kind, unit in (
            ("active-power", "kW"),
            ("reactive-power", "kVAR"),
            ("apparent-power", "VA"),
            ("power-factor", None),
        )
        for end in ("l1", "l2", "l3", "total")
    },
    "frequency": "Hz",
    **{
        f"{kind}-energy/{end}": unit
        for kind, unit in (("active", "kWh"), ("reactive", "kvarh"))
        for end in (
            *(
                f"{d}/{t}"
                for d in ("import", "export")
                for t in ("total", "tariff-1", "tariff-2", "tariff-3")
            ),
            "sum/total",
        )
    },
}


@pytest.mark.parametrize("raw", ["float", "double", "unsignedInt", "unsignedShort"])
def test_every_reading_agrees_at_every_resolution(simulate, raw):
    multipliers = {
        reading: {"voltage": "0.001", "current": "0.01", "power-factor": "0.01"}.get(
            reading.split("/")[0], "0.1"
        )
        for reading in ALL
    }
    model = meter(ALL, None if raw in ("float", "double") else multipliers, raw)
    device = simulate(model)
    first = check(model, device)
    assert all(first.values())
    for _ in range(3):
        device.advance(1, 1777)
        later = check(model, device)
    rising = "active-energy/import/tariff-1"
    assert later[rising] > first[rising]
    assert not device.readings.unknown


@pytest.mark.parametrize(
    "readings",
    [
        {"voltage/l1-n": "V", "current/l1": "A", "active-power/total": "W"},
        {"voltage/l1-unstated": "V", "current/l1": "mA", "active-power/total": "W"},
        PHASE_METER | {"active-power/total": "MW", "reactive-power/total": "var"},
    ],
    ids=["single-phase", "unstated", "no-power-factor"],
)
def test_meters_with_fewer_readings_agree(simulate, readings):
    model = meter(readings)
    check(model, simulate(model))


def test_a_meter_with_line_voltages_only(simulate):
    readings = {"voltage/l1-l2": "V", "voltage/l2-l3": "V", "voltage/l3-l1": "V"}
    currents = {f"current/l{n}": "A" for n in (1, 2, 3)}
    model = meter(readings | currents | {"active-power/total": "W"})
    v = shown(simulate(model))
    line = sum(v[r] for r in readings) / 3
    expected = line / 3**0.5 * sum(v[r] for r in currents) * 0.95
    assert v["active-power/total"] == pytest.approx(expected, rel=1e-6)


def test_the_level_is_reduced_until_the_power_and_the_counter_fit(simulate):
    readings = {"voltage/l1-n": "V", "current/l1": "A", "active-power/total": "W"}
    readings |= {"active-energy/import/total": "kWh"}
    maximum = {"voltage/l1-n": 150, "active-power/total": 100}
    model = meter(
        {r: (u, "unsignedShort", {}) for r, u in readings.items()},
        dict.fromkeys(readings, "0.1"),
    )
    for reading, limit in maximum.items():
        model["properties"][reading]["maximum"] = limit
    device = simulate(model)
    values = check(model, device)
    assert values["voltage/l1-n"] == 120
    assert 50 < values["active-power/total"] <= 100
    assert 0 < values["active-energy/import/total"] <= 6553.5 / 2


def test_negative_power_counts_as_export(simulate):
    readings = POWER_METER | {"active-energy/export/total": "kWh"}
    model = meter(readings)
    device = simulate(model, initial={"power-factor/total": -0.5})
    first = check_power(device)
    assert first["active-power/total"] < 0
    device.advance(3600, 3600)
    later = shown(device)
    assert later["active-energy/export/total"] > first["active-energy/export/total"]
    assert later["active-energy/import/total"] == first["active-energy/import/total"]


def check_power(device):
    v = shown(device)
    apparent = sum(v[f"voltage/l{n}-n"] * v[f"current/l{n}"] for n in (1, 2, 3))
    assert v["active-power/total"] * 1000 == pytest.approx(
        apparent * v["power-factor/total"], rel=1e-6
    )
    return v


def test_the_sources_come_in_order(simulate):
    readings = POWER_METER | {"frequency": "Hz"}
    model = meter(readings)
    model["properties"]["voltage/l1-n"]["default"] = 100
    model["properties"]["voltage/l2-n"]["default"] = 100
    model["properties"]["voltage/l3-n"]["default"] = 100
    device = simulate(
        model,
        {"initial": {"voltage/l2-n": 200, "voltage/l3-n": 200}},
        {"voltage/l3-n": 300},
    )
    values = check_power(device)
    assert [values[f"voltage/l{n}-n"] for n in (1, 2, 3)] == [100, 200, 300]
    assert values["frequency"] == 50
    assert device.origins["voltage/l1-n"] == "default"
    assert device.origins["voltage/l2-n"] == "data initial"
    assert device.origins["voltage/l3-n"] == "instance initial"


def test_given_results_stay_as_they_are(simulate):
    given = {
        "active-power/total": 10.25,
        "active-energy/import/total": 0,
        "power-factor/total": 0,
    }
    device = simulate(meter(POWER_METER), {"initial": given})
    device.advance(3600, 3600)
    assert {name: device.get(name) for name in given} == given


def test_tariffs_follow_a_given_total(simulate):
    readings = {
        f"active-energy/import/{end}": "kWh"
        for end in ("total", "tariff-1", "tariff-2")
    }
    model = meter(readings)
    device = simulate(model, {"initial": {"active-energy/import/total": 500}})
    device.advance(3600, 3600)
    values = check(model, device)
    assert values["active-energy/import/total"] == 500


def test_the_power_follows_generators_and_copies_follow_the_power(simulate):
    model = meter(POWER_METER)
    copy = prop("float", 2, "number", 100, "InputRegister")
    model = document(model["properties"] | {"COPY": copy})
    sine = {"kind": "sine", "center": 230, "amplitude": 20, "period": 40}
    data = {
        "generators": {"voltage/l1-n": sine},
        "bindings": {"COPY": "active-power/total"},
    }
    device = simulate(model, data)
    seen = set()
    for elapsed in (0, 10, 30):
        device.advance(elapsed, 1)
        values = check(model, device)
        assert values["COPY"] == values["active-power/total"]
        seen.add(values["COPY"])
    assert len(seen) == 3


def test_a_script_replaces_values_and_may_change_measurements(simulate):
    device = simulate(
        meter(POWER_METER | {"frequency": "Hz"}),
        script="""
def initialize(device):
    assert device.get("active-power/total") > 3
    device.set("active-energy/import/total", 7)

def tick(device, elapsed, dt):
    device.set("current/l1", 5 + elapsed)
""",
    )
    device.advance(10, 10)
    values = check_power(device)
    assert values["current/l1"] == 15
    assert values["active-energy/import/total"] == 7


def test_a_set_point_does_not_change_others_and_is_released(simulate):
    model = meter(POWER_METER)
    device = simulate(model)
    before = shown(device)
    device.force({"voltage/l1-n": 100, "active-power/total": 1})
    device.advance(1, 0)
    assert shown(device) == before | {"voltage/l1-n": 100, "active-power/total": 1}
    device.release(["voltage/l1-n", "active-power/total"])
    assert check(model, device) == before


@pytest.mark.parametrize("policy", ["hold", "overwrite"])
def test_a_value_written_by_a_client_replaces_the_present_one(simulate, policy):
    model = meter({r: (u, "unsignedShort", {}) for r, u in POWER_METER.items()})
    power = model["properties"]["active-power/total"]
    power["unit"] = "W"
    power.pop("readOnly")
    power["forms"][0]["modv:entity"] = "HoldingRegister"
    group = next(
        g
        for g in model["modpoll:acquisition"]
        if g["modpoll:members"] == ["active-power/total"]
    )
    group["modv:entity"] = "HoldingRegister"
    device = simulate(model, {"writePolicy": policy})
    original = device.get("active-power/total")
    context = RuntimeContext([device])
    address = group["modv:address"]
    assert asyncio.run(context.async_setValues(1, 6, address, [5])) is None
    assert device.get("active-power/total") == 5
    device.advance(1, 1)
    assert device.get("active-power/total") == (5 if policy == "hold" else original)
    device.release(["active-power/total"])
    assert device.get("active-power/total") == original


@pytest.mark.parametrize(
    "unit, raw, limits",
    [
        ("count", "unsignedShort", {"minimum": 0, "maximum": 65535}),
        ("count", "unsignedShort", {"minimum": 0, "maximum": 100}),
        ("count", "short", {}),
        ("mA", "float", {"minimum": 0, "maximum": 20}),
        ("V", "float", {"minimum": -0.5, "maximum": 0.5}),
        ("°C", "short", {"minimum": 100}),
        ("mV", "float", {"exclusiveMaximum": -5}),
    ],
)
def test_analog_channels_differ_inside_the_declared_range(simulate, unit, raw, limits):
    model = meter(
        {f"analog-input/channel-{n}": (unit, raw, limits) for n in (0, 1, 2, 7, 12)}
    )
    values = list(shown(simulate(model)).values())
    assert len(set(values)) == len(values)
    low = limits.get("minimum", -(2**15))
    high = limits.get("maximum", limits.get("exclusiveMaximum", 2**16))
    assert all(low < value < high for value in values)


def test_digital_channels_alternate(simulate):
    kinds = {
        f"digital-{kind}/channel-{n}": (None, "boolean", {})
        for kind in ("input", "output")
        for n in (4, 2, 11, 6)
    }
    device = simulate(meter(kinds))
    for kind in ("input", "output"):
        states = [device.get(f"digital-{kind}/channel-{n}") for n in (2, 4, 6, 11)]
        assert states == [True, False, True, False]


def test_unknown_tags_and_units_stay_zero_and_are_logged(simulate, caplog):
    readings = {
        "voltage/l1-n": "furlong",
        "current/l1": "A",
        "pv-voltage/mppt-1": "V",
        "active-power/total": None,
        "frequency": "Hz",
    }
    device = simulate(meter(readings), initial={"frequency": 60})
    values = shown(device)
    assert [n for n, v in values.items() if v == 0] == [
        "voltage/l1-n",
        "pv-voltage/mppt-1",
        "active-power/total",
    ]
    (record,) = [r for r in caplog.records if "reading tag" in r.message]
    assert "voltage/l1-n (unit furlong)" in record.message
    assert "pv-voltage/mppt-1 (unknown reading)" in record.message
    assert "active-power/total (no unit)" in record.message
    assert "frequency" not in record.message and "current" not in record.message


def test_values_of_the_model_and_the_data_win_on_shared_registers(simulate, caplog):
    readings = {"voltage/l1-n": ("V", "unsignedShort", {}), "current/l1": "A"}
    properties = meter(readings)["properties"]
    same = prop("unsignedShort", 1, "integer", 0, "InputRegister")
    device = simulate(document(properties | {"RAW": same}), {"initial": {"RAW": 77}})
    assert device.get("voltage/l1-n") == 77
    assert device.get("current/l1") == 5
    # A limit of an untagged point on the same register does not stop modsim.
    limited = document(properties | {"RAW": same | {"maximum": 9}})
    assert simulate(limited).get("voltage/l1-n") == 0
    assert "voltage/l1-n (overlapping point)" in caplog.text


def test_points_without_tags_are_left_alone(simulate):
    model = meter(PHASE_METER)
    for point in model["properties"].values():
        del point["@type"]
    device = simulate(model)
    device.advance(5, 5)
    assert set(shown(device).values()) == {0}
    assert device.readings is None


def test_points_in_the_data_have_the_same_values_with_and_without_tags(simulate):
    model = meter(POWER_METER)
    untagged = json.loads(json.dumps(model))
    for point in untagged["properties"].values():
        del point["@type"]
    noise = {"kind": "noise", "minimum": 220, "maximum": 240}
    data = {
        "seed": 7,
        "initial": {"power-factor/total": 0.983, "active-power/total": 10.2},
        "generators": {
            "voltage/l1-n": noise,
            "voltage/l2-n": noise,
            "active-energy/import/total": {
                "kind": "ramp",
                "start": 5,
                "rate": 1,
                "minimum": 0,
                "maximum": 50,
            },
        },
        "bindings": {"voltage/l3-n": "voltage/l2-n"},
    }
    names = data["initial"].keys() | data["generators"].keys() | data["bindings"].keys()
    seen = []
    for document_ in (model, untagged):
        device = simulate(document_, data)
        states = [{name: device.get(name) for name in names}]
        for elapsed in range(1, 6):
            device.advance(elapsed, 1)
            states.append({name: device.get(name) for name in names})
        seen.append(states)
    assert seen[0] == seen[1]
