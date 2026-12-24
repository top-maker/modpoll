"""What modpoll reads from modsim, without a data file, of models with reading tags.

The tagged models are those in this repository, copies of the trial and example models with
the tags below, and the 12 catalog models with the tags of test_catalog_report_points.py.
The catalog models need the network.
"""

import json
import subprocess
import time

import pytest

from conftest import ROOT, read_values, simulator
from test_catalog_report_points import MODELS, catalog, load, tags

__all__ = ["catalog"]
Readings = load("reading_rules", "packages/modsim/tests/reading_rules.py").Readings

TRIAL = "packages/modpoll-wot/tests/fixtures/trial"
VOLTAGES = "voltage/l1-n voltage/l2-n voltage/l3-n"
CURRENTS = "current/l1 current/l2 current/l3"
LOCAL = {
    f"{TRIAL}/sungrow-sh10rt.tm.json": tags(
        (VOLTAGES, "grid_voltage_a grid_voltage_b grid_voltage_c"),
        (CURRENTS, "phase_current_a phase_current_b phase_current_c"),
        (
            "active-power/total reactive-power/total",
            "total_active_power reactive_power",
        ),
        ("power-factor/total frequency", "power_factor grid_frequency"),
        (
            "active-energy/import/total active-energy/export/total",
            "total_import_energy total_export_energy",
        ),
    ),
    f"{TRIAL}/schneider-atv320.tm.json": tags(
        ("frequency current/l1", "output_frequency motor_current"),
        ("voltage/l1-l2", "mains_voltage"),
    ),
    f"{TRIAL}/omron-e5cc-rx2asm-002.tm.json": tags(("current/l1", "heater_current_1")),
    "packages/modpoll/contrib/eastron/sdm72d-m.td.json": tags(
        *(
            (
                f"voltage/l{n}-n current/l{n} active-power/l{n} apparent-power/l{n} "
                f"reactive-power/l{n} power-factor/l{n}",
                f"PHASE_{n}_LINE_TO_NEUTRAL_VOLTS PHASE_{n}_CURRENT PHASE_{n}_ACTIVE_POWER "
                f"PHASE_{n}_APPARENT_POWER PHASE_{n}_REACTIVE_POWER PHASE_{n}_POWER_FACTOR",
            )
            for n in (1, 2, 3)
        ),
        (
            "active-power/total apparent-power/total reactive-power/total "
            "power-factor/total frequency",
            "TOTAL_SYSTEM_POWER TOTAL_SYSTEM_VOLT_AMPS TOTAL_SYSTEM_VAR "
            "TOTAL_SYSTEM_POWER_FACTOR FREQUENCY_OF_SUPPLY_VOLTAGES",
        ),
        (
            "voltage/l1-l2 voltage/l2-l3 voltage/l3-l1",
            "LINE_1_TO_LINE_2_VOLTS LINE_2_TO_LINE_3_VOLTS LINE_3_TO_LINE_1_VOLTS",
        ),
        (
            "active-energy/import/total active-energy/export/total "
            "active-energy/sum/total reactive-energy/unstated/total",
            "IMPORT_ACTIVE_ENERGY EXPORT_ACTIVE_ENERGY "
            "TOTAL_ACTIVE_ENERGY TOTAL_REACTIVE_ENERGY",
        ),
    ),
}


def tagged_files():
    """Every Thing Model and Thing Description of the repository that has reading tags."""
    names = subprocess.check_output(
        ["git", "ls-files", "-z", "*.tm.json", "*.td.json"], cwd=ROOT, text=True
    )
    return [
        name
        for name in names.split("\0")
        if name
        and any(
            "modpoll:reading/" in str(prop.get("@type"))
            for prop in json.loads((ROOT / name).read_text())["properties"].values()
        )
    ]


def tagged(source, readings):
    model = json.loads(source.read_text())
    for point, reading in readings.items():
        model["properties"][point]["@type"] = f"modpoll:reading/{reading}"
    return model


def check(tmp_path, model):
    path = tmp_path / "model.json"
    path.write_text(json.dumps(model))
    with simulator(tmp_path, "tcp", path, None) as address:
        values = read_values(tmp_path, "tcp", address, path)
    readings = Readings(model, values)
    readings.check()
    channels = {}
    for reading, name in readings.points.items():
        if "/channel-" not in reading:
            assert values[name], f"{reading} is zero"
            continue
        kind, number = reading.split("/channel-")
        channels.setdefault(kind, {})[int(number)] = name
    for kind, names in channels.items():
        found = [values[names[number]] for number in sorted(names)]
        if kind.startswith("digital"):
            assert all(a != b for a, b in zip(found, found[1:]))
            continue
        assert len(set(found)) == len(found)
        for name in names.values():
            prop = model["properties"][name]
            assert prop["minimum"] < values[name] < prop["maximum"]
    assert "gives no value" not in (tmp_path / "modsim-tcp.log").read_text()


@pytest.mark.parametrize("name", LOCAL)
def test_trial_and_example_models(tmp_path, name):
    check(tmp_path, tagged(ROOT / name, LOCAL[name]))


def test_tagged_models_of_the_repository(tmp_path):
    for name in tagged_files():
        check(tmp_path, json.loads((ROOT / name).read_text()))


@pytest.mark.parametrize("product", MODELS)
def test_catalog_models(catalog, tmp_path, product):
    source = catalog / "products" / product / "model.tm.json"
    check(tmp_path, tagged(source, MODELS[product][0]))


def test_the_energy_rises_while_modsim_runs(catalog, tmp_path):
    product = "schneider-electric/iem3255"
    source = catalog / "products" / product / "model.tm.json"
    path = tmp_path / "model.json"
    path.write_text(json.dumps(tagged(source, MODELS[product][0])))
    counter = "ACTIVE_ENERGY_IMPORT_TOTAL"
    with simulator(tmp_path, "tcp", path, None) as address:
        first = read_values(tmp_path, "tcp", address, path)[counter]
        deadline = time.monotonic() + 30
        while read_values(tmp_path, "tcp", address, path)[counter] <= first:
            assert time.monotonic() < deadline
