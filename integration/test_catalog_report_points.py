"""What ``modpoll --report`` reads of the 12 catalog models once they carry reading tags.

The test copies are the models pinned in catalog-fingerprints.json, with the current
identifiers and the reading tags that the catalog plans for them
(top-maker/open-modbus-catalog#40). The tags are test data here. The test needs the network.
"""

from importlib.util import module_from_spec, spec_from_file_location
import json
import subprocess
import sys

import pytest

from conftest import ROOT

LOCK = ROOT / "integration/catalog-fingerprints.json"
FUNCTIONS = {"Coil": 1, "DiscreteInput": 2, "HoldingRegister": 3, "InputRegister": 4}


def load(name, path):
    spec = spec_from_file_location(name, ROOT / path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


recording_device = load(
    "recording_device", "packages/modpoll/tests/recording_device.py"
).recording_device


def tags(*pairs):
    """{point: reading} from (readings, points) pairs of space-separated names."""
    return {
        point: reading
        for readings, points in pairs
        for reading, point in zip(readings.split(), points.split(), strict=True)
    }


def channels(reading, point, count):
    return {point.format(n): f"{reading}/channel-{n}" for n in range(count)}


PHASES = "voltage/l1-n voltage/l2-n voltage/l3-n current/l1 current/l2 current/l3"
TOTALS = "frequency active-power/total power-factor/total"
ACTIVE = "active-energy/import/total active-energy/export/total"
REACTIVE = "reactive-energy/import/total reactive-energy/export/total"
TARIFFS = " ".join(
    f"{kind}-energy/{direction}/tariff-{n}"
    for kind in ("active", "reactive")
    for n in (1, 2)
    for direction in ("import", "export")
)

SDM72 = tags(
    (PHASES, "V_L1_N V_L2_N V_L3_N I_L1 I_L2 I_L3"),
    (TOTALS, "FREQUENCY P_TOTAL POWER_FACTOR_TOTAL"),
    (f"{ACTIVE} reactive-energy/unstated/total", "E_IMPORT E_EXPORT EQ_TOTAL"),
)
P2000 = tags(
    (
        "voltage/l1-unstated voltage/l2-unstated voltage/l3-unstated",
        "VOLTAGE_A VOLTAGE_B VOLTAGE_C",
    ),
    ("current/l1 current/l2 current/l3", "CURRENT_A CURRENT_B CURRENT_C"),
    (ACTIVE, "ACTIVE_ENERGY_IMPORT_TOTAL ACTIVE_ENERGY_EXPORT_TOTAL"),
)
SIEMENS = tags(
    (
        PHASES,
        "VOLTAGE_L1_N VOLTAGE_L2_N VOLTAGE_L3_N CURRENT_L1 CURRENT_L2 CURRENT_L3",
    ),
    (TOTALS, "FREQUENCY ACTIVE_POWER_TOTAL POWER_FACTOR_TOTAL"),
    (
        TARIFFS,
        "ACTIVE_ENERGY_IMPORT_T1 ACTIVE_ENERGY_EXPORT_T1 "
        "ACTIVE_ENERGY_IMPORT_T2 ACTIVE_ENERGY_EXPORT_T2 "
        "REACTIVE_ENERGY_IMPORT_T1 REACTIVE_ENERGY_EXPORT_T1 "
        "REACTIVE_ENERGY_IMPORT_T2 REACTIVE_ENERGY_EXPORT_T2",
    ),
)
TARIFF_2 = {point for point in SIEMENS if point.endswith("_T2")}

# Per model: the tags; then the number of tagged and identity points, which #40 also gives
# for the default Thing Model (its read blocks differ: these copies keep the present ones);
# then the tagged points that are not the lowest number of their group.
MODELS = {
    "advantech/adam-4017plus": (
        channels("analog-input", "AI{}_RAW", 8),
        10,
        {f"AI{n}_RAW" for n in range(1, 8)},
    ),
    "advantech/adam-5017uh": (
        channels("analog-input", "AI{}_RAW", 8),
        8,
        {f"AI{n}_RAW" for n in range(1, 8)},
    ),
    "advantech/adam-6050": (
        channels("digital-input", "DI{}", 12) | channels("digital-output", "DO{}", 6),
        18,
        {f"DI{n}" for n in range(1, 12)} | {f"DO{n}" for n in range(1, 6)},
    ),
    "eastron/sdm120-m": (
        tags(
            ("voltage/l1-n current/l1", "VOLTAGE CURRENT"),
            (TOTALS, "FREQUENCY ACTIVE_POWER POWER_FACTOR"),
            (ACTIVE, "IMPORT_ACTIVE_ENERGY EXPORT_ACTIVE_ENERGY"),
            (REACTIVE, "IMPORT_REACTIVE_ENERGY EXPORT_REACTIVE_ENERGY"),
        ),
        10,
        set(),
    ),
    "eastron/sdm72d-m-2": (SDM72, 13, set()),
    "eastron/sdm72d-m": (SDM72, 13, set()),
    "microstar/p2000-d": (P2000, 8, set()),
    "microstar/p2000-t": (P2000, 8, set()),
    "schneider-electric/iem3255": (
        tags(
            (
                PHASES,
                "VOLTAGE_L1_N VOLTAGE_L2_N VOLTAGE_L3_N CURRENT_L1 CURRENT_L2 CURRENT_L3",
            ),
            (TOTALS, "FREQUENCY ACTIVE_POWER_TOTAL POWER_FACTOR_TOTAL_IEC"),
            (ACTIVE, "ACTIVE_ENERGY_IMPORT_TOTAL ACTIVE_ENERGY_EXPORT_TOTAL"),
            (REACTIVE, "REACTIVE_ENERGY_IMPORT_TOTAL REACTIVE_ENERGY_EXPORT_TOTAL"),
        ),
        13,
        set(),
    ),
    "schneider-electric/pm5560": (
        tags(
            (
                PHASES,
                "VOLTAGE_A_N VOLTAGE_B_N VOLTAGE_C_N CURRENT_A CURRENT_B CURRENT_C",
            ),
            (TOTALS, "FREQUENCY ACTIVE_POWER_TOTAL POWER_FACTOR_TOTAL_IEC"),
            (ACTIVE, "ACTIVE_ENERGY_DELIVERED ACTIVE_ENERGY_RECEIVED"),
            (REACTIVE, "REACTIVE_ENERGY_DELIVERED REACTIVE_ENERGY_RECEIVED"),
        ),
        14,
        set(),
    ),
    "siemens/pac2200": (SIEMENS, 17, TARIFF_2),
    "siemens/pac3200": (SIEMENS, 17, TARIFF_2),
}


@pytest.fixture(scope="module")
def catalog(tmp_path_factory):
    directory = tmp_path_factory.mktemp("catalog")
    fetch_models = load("fetch_models", "packages/modsim/tools/fetch-models.py")
    # Verifies each pinned hash, then replaces the two identifiers and nothing else.
    fetch_models.fetch(LOCK, directory)
    return directory


def blocks_of(model, points):
    """(function code, address, quantity) of each read block that holds one of the points."""
    return [
        (FUNCTIONS[block["modv:entity"]], block["modv:address"], block["modv:quantity"])
        for block in model["modpoll:acquisition"]
        if points & set(block["modpoll:members"])
    ]


def test_the_table_names_every_pinned_model():
    files = json.loads(LOCK.read_text())["files"]
    assert {path.split("/", 1)[1].rsplit("/", 1)[0] for path in files} == set(MODELS)


@pytest.mark.parametrize("product", MODELS)
def test_a_report_reads_one_point_for_each_reading(catalog, tmp_path, product):
    readings, count, higher = MODELS[product]
    model = json.loads((catalog / "products" / product / "model.tm.json").read_text())
    identity = {name for name, prop in model["properties"].items() if "const" in prop}
    for point, reading in readings.items():
        model["properties"][point]["@type"] = f"modpoll:reading/{reading}"
    default_points = set(readings) | identity
    assert len(default_points) == count
    copy = tmp_path / "model.tm.json"
    copy.write_text(json.dumps(model))

    report = tmp_path / "report.json"
    with recording_device() as (port, requests):
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "modpoll",
                "-f",
                str(copy),
                "--tcp",
                "127.0.0.1",
                "--tcp-port",
                str(port),
                "--interval",
                "0",
                "--report",
                str(report),
            ],
            capture_output=True,
            text=True,
            timeout=60,
            cwd=tmp_path,
            stdin=subprocess.DEVNULL,
        )

    expected = default_points - higher
    assert report.is_file(), result.stdout + result.stderr
    assert {p["property"] for p in json.loads(report.read_text())["points"]} == expected
    assert requests == blocks_of(model, expected)
