"""Point fingerprints and verification report contract."""

from copy import deepcopy
from decimal import Decimal, localcontext
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

import pytest

from modpoll_wot import (
    REPORT_VERSION,
    ReportError,
    export_td,
    identity_constants,
    identity_result,
    model_fingerprint,
    parse_model,
    point_fingerprints,
    validate_report,
)
from modpoll_wot.profile import instantiate
from modpoll_wot.verification import canonical_point, fingerprint

FIXTURES = Path(__file__).parent / "fixtures"
NUMERIC = FIXTURES / "numeric.tm.json"


def numeric():
    return json.loads(NUMERIC.read_bytes())


# modsim.tm.json is the 37-point fixture modpoll compares with 1.x; conformance.tm.json (SIM-08)
# adds every byte and word order and each profile extension; edge-cases.tm.json adds the values at
# the limits. A write-only property has null instead of a canonical text and a fingerprint.
@pytest.mark.parametrize(
    "vector_file",
    [
        "modsim.fingerprints.json",
        "conformance.fingerprints.json",
        "edge-cases.fingerprints.json",
    ],
)
def test_shared_vectors_pin_the_canonical_encoding(vector_file):
    vectors = json.loads((FIXTURES / vector_file).read_bytes())
    _, effective = instantiate(json.loads((FIXTURES / vectors["model"]).read_bytes()))
    points = {name: point for name, point in vectors["points"].items() if point}
    assert vectors["points"].keys() == effective["properties"].keys()
    for name in vectors["points"].keys() - points.keys():
        assert canonical_point(effective["properties"][name]) is None
    for name, expected in points.items():
        point = canonical_point(effective["properties"][name])
        canonical = json.dumps(
            point, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
        assert canonical == expected["canonical"]
        assert fingerprint(point) == expected["fingerprint"]
        assert (
            expected["fingerprint"] == "pf1:" + sha256(canonical.encode()).hexdigest()
        )
    payload = (FIXTURES / vectors["model"]).read_bytes()
    assert points.keys() == point_fingerprints(payload).keys()
    unique = sorted({point["fingerprint"] for point in points.values()})
    encoded = json.dumps(unique, separators=(",", ":")).encode()
    assert vectors["fingerprint"] == "mf1:" + sha256(encoded).hexdigest()
    assert model_fingerprint(payload) == vectors["fingerprint"]


def test_instance_data_and_spelling_do_not_change_fingerprints():
    source = numeric()
    baseline = point_fingerprints(source)
    td = export_td(source, host="192.0.2.10", port=1502, unit_id=7)
    assert point_fingerprints(td) == baseline

    edited = numeric()
    props = edited["properties"]
    props["total"] = props.pop("counter")
    props["total"]["description"] = "Renamed in a fork"
    props["total"]["unit"] = "count"
    edited["modpoll:acquisition"][0]["modpoll:members"][0] = "total"
    form = props["signed"]["forms"][0]
    form["modv:mostSignificantByte"] = True
    form["modv:mostSignificantWord"] = True
    edited["title"] = "Forked pilot"
    edited["description"] = "Cosmetic fork"
    edited["modpoll:acquisition"][0]["modpoll:members"].reverse()
    renamed = point_fingerprints(edited)
    assert renamed["total"] == baseline["counter"]
    assert renamed["signed"] == baseline["signed"]
    assert model_fingerprint(edited) == model_fingerprint(source)
    assert model_fingerprint(td) == model_fingerprint(source)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("modv:address", 40003),
        ("modv:type", "xsd:unsignedShort"),
        ("modv:mostSignificantByte", False),
    ],
)
def test_mapping_changes_split_fingerprints(field, value):
    source = numeric()
    source["properties"]["signed"]["forms"][0][field] = value
    if field == "modv:type":
        source["properties"]["signed"]["minimum"] = 0
    assert (
        point_fingerprints(source)["signed"] != point_fingerprints(numeric())["signed"]
    )
    assert model_fingerprint(source) != model_fingerprint(numeric())


def test_multiplier_is_compared_as_a_decimal():
    def with_multiplier(value):
        source = numeric()
        source["properties"]["measurement"]["forms"][0]["modpoll:multiplier"] = value
        return point_fingerprints(source)["measurement"]

    assert with_multiplier(0.1) == with_multiplier("0.10") == with_multiplier("1E-1")
    assert with_multiplier(100) == with_multiplier("1e2")
    assert with_multiplier(0.1) != with_multiplier(0.01)


def test_the_decimal_context_of_the_caller_does_not_round_a_multiplier():
    vectors = json.loads((FIXTURES / "edge-cases.fingerprints.json").read_bytes())
    payload = (FIXTURES / vectors["model"]).read_bytes()
    with localcontext() as context:
        context.prec = 3
        context.Emax = 5
        context.Emin = -5
        assert model_fingerprint(payload) == vectors["fingerprint"]
        members = {
            member.property: member.multiplier
            for group in parse_model(json.loads(payload)).groups
            for member in group.members
        }
    assert members["multiplier_digits_15"] == Decimal("123.456789012345")
    assert members["multiplier_smallest"] == Decimal("1e-30")


def test_write_only_points_have_no_fingerprint():
    source = numeric()
    prop = source["properties"]["counter"]
    prop.pop("readOnly")
    prop["writeOnly"] = True
    prop["forms"][0]["op"] = "writeproperty"
    assert "counter" not in point_fingerprints(source)


def test_adding_or_removing_a_readable_point_changes_the_model_fingerprint():
    source = numeric()
    del source["properties"]["signed"]
    source["modpoll:acquisition"][0]["modpoll:members"].remove("signed")
    assert model_fingerprint(source) != model_fingerprint(numeric())


def report_for(payload):
    prints = point_fingerprints(payload)
    return {
        "reportVersion": 6,
        "model": {
            "sha256": sha256(payload).hexdigest(),
            "fingerprint": model_fingerprint(payload),
            "source": "catalog",
            "ref": "f" * 40,
        },
        "tool": {"name": "modpoll", "version": "2.1.0a1", "interpreter": "0.3.0a1"},
        "transport": "tcp",
        "date": "2026-11-09",
        "environment": {"firmware": "A2.15", "configuration": "range 0x07 on AI0"},
        "points": [
            {
                "property": "counter",
                "fingerprint": prints["counter"],
                "read": "ok",
                "expected": "confirmed",
            },
            {
                "property": "signed",
                "fingerprint": prints["signed"],
                "read": "exception",
                "exceptionCode": 2,
                "expected": "unchecked",
            },
        ],
    }


def test_a_report_validates_against_its_exact_model():
    payload = NUMERIC.read_bytes()
    report = report_for(payload)
    validate_report(report)
    validate_report(report, model=payload)

    other = json.dumps(numeric()).encode()
    with pytest.raises(ReportError, match="/model/sha256"):
        validate_report(report, model=other)

    stale = deepcopy(report)
    stale["model"]["fingerprint"] = "mf1:" + "0" * 64
    with pytest.raises(ReportError, match="/model/fingerprint"):
        validate_report(stale, model=payload)

    forked = deepcopy(report)
    forked["points"][0]["fingerprint"] = "pf1:" + "0" * 64
    with pytest.raises(ReportError, match="/points/0/fingerprint"):
        validate_report(forked, model=payload)

    unknown = deepcopy(report)
    unknown["points"][0]["property"] = "missing"
    with pytest.raises(ReportError, match="no readable property missing"):
        validate_report(unknown, model=payload)


def mutate(path, value):
    report = report_for(NUMERIC.read_bytes())
    *parents, key = path
    target = report
    for part in parents:
        target = target[part]
    if value is KeyError:
        del target[key]
    else:
        target[key] = value
    return report


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("host",), "192.0.2.10"),
        (("environment", "serialNumber"), "SN123"),
        (("points", 0, "value"), 12),
        (("points", 1, "exceptionCode"), KeyError),
        (("points", 0, "exceptionCode"), 2),
        (("points", 1, "expected"), "confirmed"),
        (("points", 0, "fingerprint"), "sha256:" + "0" * 64),
        (("model", "ref"), KeyError),
        (("model", "fingerprint"), KeyError),
        (("model", "fingerprint"), "pf1:" + "0" * 64),
        (("model", "ref"), "main"),
        (("product",), "Example/Numeric"),
        (("device",), "example/numeric-pilot"),
        (("environment", "carrier"), "example/chassis"),
        (("reportVersion",), 7),
        (("model", "path"), "models/numeric-pilot.tm.json"),
        (("date",), "2026-11-09T10:00:00Z"),
        (("points",), []),
    ],
)
def test_reports_reject_private_or_inconsistent_fields(path, value):
    with pytest.raises(ReportError):
        validate_report(mutate(path, value))


def test_model_source_rules():
    workspace = mutate(("model", "source"), "workspace")
    del workspace["model"]["ref"]
    with pytest.raises(ReportError):
        validate_report(workspace)
    workspace["model"]["ref"] = "fork-3"
    validate_report(workspace)

    local = mutate(("model", "source"), "local")
    with pytest.raises(ReportError):
        validate_report(local)
    del local["model"]["ref"]
    validate_report(local)


def test_duplicate_points_are_rejected():
    report = report_for(NUMERIC.read_bytes())
    report["points"].append(dict(report["points"][0]))
    with pytest.raises(ReportError, match="duplicate properties"):
        validate_report(report)


def test_cli_fingerprints_and_validates_reports(tmp_path):
    def cli(*args):
        return subprocess.run(
            [sys.executable, "-m", "modpoll_wot", *map(str, args)],
            capture_output=True,
            text=True,
        )

    printed = cli("fingerprint", NUMERIC)
    assert printed.returncode == 0
    assert json.loads(printed.stdout) == {
        "model": model_fingerprint(NUMERIC.read_bytes()),
        "points": point_fingerprints(NUMERIC.read_bytes()),
    }

    report = tmp_path / "report.json"
    report.write_text(json.dumps(report_for(NUMERIC.read_bytes())))
    checked = cli("validate-report", report, "--model", NUMERIC)
    assert checked.returncode == 0, checked.stderr
    assert "hash and fingerprints" in checked.stdout

    report.write_text(json.dumps(mutate(("host",), "192.0.2.10")))
    rejected = cli("validate-report", report)
    assert rejected.returncode == 1
    assert "Additional properties" in rejected.stderr


def test_fixture_report_matches_its_model():
    report = json.loads((FIXTURES / "numeric.report.json").read_bytes())
    assert report == report_for(NUMERIC.read_bytes())


@pytest.mark.parametrize("version", [3, 4, 5])
def test_an_older_report_asks_for_a_new_read(version):
    report = report_for(NUMERIC.read_bytes())
    report["reportVersion"] = version
    with pytest.raises(ReportError, match="read the device again"):
        validate_report(report)


@pytest.mark.parametrize("version", [7, "6", None, [6]])
def test_unknown_report_version_is_rejected(version):
    report = report_for(NUMERIC.read_bytes())
    report["reportVersion"] = version
    with pytest.raises(ReportError, match="unsupported report version"):
        validate_report(report)


def test_a_report_may_name_its_product():
    report = report_for(NUMERIC.read_bytes())
    report["product"] = "example/numeric-pilot"
    validate_report(report, model=NUMERIC.read_bytes())


def test_a_report_holds_1_to_32_points():
    report = report_for(NUMERIC.read_bytes())
    point = report["points"][0]
    report["points"] = [{**point, "property": f"p{n}"} for n in range(32)]
    validate_report(report)
    report["points"].append({**point, "property": "p32"})
    with pytest.raises(ReportError, match="/points: .*too long"):
        validate_report(report)
    report["points"] = report["points"][:1]
    validate_report(report)


def test_present_but_invalid_product_is_still_rejected():
    report = report_for(NUMERIC.read_bytes())
    report["product"] = "Example/Numeric"
    with pytest.raises(ReportError):
        validate_report(report)


def test_a_report_date_must_be_a_calendar_date():
    report = json.loads((FIXTURES / "numeric.report.json").read_text())
    validate_report(report)
    for impossible in ("2026-02-31", "2026-02-29", "2026-04-31"):
        with pytest.raises(ReportError, match="/date: .* is not a calendar date"):
            validate_report({**report, "date": impossible})
    validate_report({**report, "date": "2028-02-29"})


def test_the_public_interface_is_the_package_top_level():
    import importlib.metadata

    import modpoll_wot

    assert modpoll_wot.__version__ == importlib.metadata.version("modpoll-wot")
    assert set(modpoll_wot.__all__) <= set(dir(modpoll_wot))
    for name in ("MAX_BYTES", "load_document", "type_width"):
        assert name in modpoll_wot.__all__
    assert (Path(modpoll_wot.__file__).parent / "py.typed").is_file()


# VER-01: identity points declare their documented value with const; the report records whether it matched.
def identity_model():
    source = numeric()
    source["properties"]["counter"]["const"] = 7
    return json.dumps(source).encode()


def identity_report(payload, **counter):
    report = report_for(payload)
    report["points"][0].update(counter)
    return report


def test_const_marks_identity_points_without_changing_fingerprints():
    payload = identity_model()
    assert identity_constants(payload) == {"counter": 7}
    assert identity_constants(NUMERIC.read_bytes()) == {}
    assert point_fingerprints(payload) == point_fingerprints(NUMERIC.read_bytes())
    assert model_fingerprint(payload) == model_fingerprint(NUMERIC.read_bytes())


def test_write_only_points_are_not_identity_points():
    source = numeric()
    prop = source["properties"]["counter"]
    prop.pop("readOnly")
    prop["writeOnly"] = True
    prop["forms"][0]["op"] = "writeproperty"
    prop["const"] = 7
    assert identity_constants(source) == {}


@pytest.mark.parametrize(
    ("expected", "value", "result"),
    [
        (137, 137, "match"),
        (137, 137.0, "match"),
        (137, 132, "mismatch"),
        (1, True, "mismatch"),
        (True, True, "match"),
        ("ADAM-5017UH", "ADAM-5017UH", "match"),
        ("ADAM-5017UH", "ADAM-5017UH ", "mismatch"),
        (137, None, "mismatch"),
    ],
)
def test_identity_result_follows_json_schema_const(expected, value, result):
    assert identity_result(expected, value) == result


def test_a_read_identity_point_carries_its_result_and_constant():
    payload = identity_model()
    assert REPORT_VERSION == 6
    for identity in ("match", "mismatch"):
        validate_report(
            identity_report(payload, identity=identity, const=7), model=payload
        )
    # The constant is compared like a JSON Schema const.
    validate_report(
        identity_report(payload, identity="match", const=7.0), model=payload
    )

    with pytest.raises(ReportError, match="identity is required"):
        validate_report(identity_report(payload), model=payload)
    with pytest.raises(ReportError, match="counter declares no const"):
        validate_report(
            identity_report(NUMERIC.read_bytes(), identity="match", const=7),
            model=NUMERIC.read_bytes(),
        )
    with pytest.raises(ReportError, match="/points/0/const: is not the const"):
        validate_report(
            identity_report(payload, identity="match", const=8), model=payload
        )


@pytest.mark.parametrize("alone", [{"identity": "match"}, {"const": 7}])
def test_identity_and_const_come_together(alone):
    with pytest.raises(ReportError, match="/points/0: .*dependency"):
        validate_report(identity_report(identity_model(), **alone))


def test_identity_is_only_a_result_of_a_successful_read():
    payload = identity_model()
    failed = identity_report(
        payload, read="no-response", expected="unchecked", identity="match", const=7
    )
    with pytest.raises(ReportError):
        validate_report(failed)
    del failed["points"][0]["identity"], failed["points"][0]["const"]
    validate_report(failed, model=payload)
    with pytest.raises(ReportError):
        validate_report(identity_report(payload, identity="unknown", const=7))
