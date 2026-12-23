"""check_report: does a verification report fit a product, and what does it verify?"""

from hashlib import sha256
import json

import pytest

from modpoll_wot import (
    ReportError,
    check_report,
    identity_constants,
    model_fingerprint,
    point_fingerprints,
)


def thing_model(title="meter", **points):
    """A small TM. Each point is (address, reading or None[, const]) of one register."""
    properties, groups = {}, []
    for name, (address, reading, *const) in points.items():
        form = {
            "op": "readproperty",
            "contentType": "application/octet-stream",
            "modv:entity": "HoldingRegister",
            "modv:address": address,
            "modv:quantity": 1,
            "modv:type": "xsd:unsignedShort",
        }
        prop = {"type": "integer", "readOnly": True, "forms": [form]}
        if reading:
            prop["@type"] = f"modpoll:reading/{reading}"
        if const:
            prop["const"] = const[0]
        properties[name] = prop
        groups.append(
            {
                "modv:entity": "HoldingRegister",
                "modv:address": address,
                "modv:quantity": 1,
                "modpoll:members": [name],
            }
        )
    # Points of the same register share one request.
    merged = {}
    for group in groups:
        first = merged.setdefault(group["modv:address"], group)
        if first is not group:
            first["modpoll:members"] += group["modpoll:members"]
    document = {
        "@context": [
            "https://www.w3.org/2022/wot/td/v1.1",
            {
                "modpoll": "https://w3id.org/modpoll/vocab#",
                "modv": "https://www.w3.org/2019/wot/modbus",
                "xsd": "http://www.w3.org/2001/XMLSchema#",
            },
        ],
        "@type": "tm:ThingModel",
        "title": title,
        "modpoll:version": "1.0",
        "properties": properties,
        "modpoll:acquisition": list(merged.values()),
    }
    return json.dumps(document).encode()


def report_of(model, *names, **changes):
    """The report that reading ``names`` of ``model`` gives; ``changes`` edits one entry."""
    prints = point_fingerprints(model)
    constants = identity_constants(model)
    points = []
    for name in names:
        entry = {
            "property": name,
            "fingerprint": prints[name],
            "read": "ok",
            "expected": "unchecked",
        }
        if name in constants:
            entry.update(identity="match", const=constants[name])
        entry.update(changes.get(name, {}))
        points.append(entry)
    return {
        "reportVersion": 6,
        "model": {
            "sha256": sha256(model).hexdigest(),
            "fingerprint": model_fingerprint(model),
            "source": "local",
        },
        "tool": {"name": "modpoll", "version": "2.0.0a1", "interpreter": "0.8.0a1"},
        "transport": "tcp",
        "date": "2026-12-01",
        "points": points,
    }


METER = thing_model(
    code=(0, None, 137),
    voltage=(1, "voltage/l1-n"),
    current=(2, "current/l1"),
    status=(3, None),
)


def test_a_report_is_counted_against_the_receivers_model():
    result = check_report(report_of(METER, "code", "voltage"), [METER])
    assert result.model == METER
    assert (result.verified, result.readings, result.points) == (1, 2, 4)
    assert result.rejected == ()


def test_a_point_of_another_product_is_refused():
    other = thing_model(code=(0, None, 137), power=(9, "power/total"))
    with pytest.raises(ReportError, match="no point for report point power"):
        check_report(report_of(other, "code", "power"), [METER])


def test_a_missing_identity_point_is_refused():
    with pytest.raises(ReportError, match="identity point code is not in the report"):
        check_report(report_of(METER, "voltage"), [METER])


@pytest.mark.parametrize(
    "entry", [{"identity": "mismatch"}, {"read": "no-response", "identity": None}]
)
def test_an_identity_point_without_a_match_is_refused(entry):
    report = report_of(METER, "code", "voltage", code=entry)
    if entry.get("identity", "") is None:
        del report["points"][0]["identity"], report["points"][0]["const"]
    with pytest.raises(ReportError, match="identity point code has no match"):
        check_report(report, [METER])


@pytest.mark.parametrize("const", [138, "137"])
def test_products_that_differ_only_in_const_are_told_apart(const):
    twin = thing_model(
        code=(0, None, const),
        voltage=(1, "voltage/l1-n"),
        current=(2, "current/l1"),
        status=(3, None),
    )
    assert point_fingerprints(twin) == point_fingerprints(METER)
    with pytest.raises(ReportError, match="identity point code .*other const"):
        check_report(report_of(twin, "code", "voltage"), [METER])


def test_const_keeps_json_types():
    one = thing_model(code=(0, None, 1), voltage=(1, "voltage/l1-n"))
    report = report_of(one, "code", "voltage")
    report["points"][0]["const"] = True
    with pytest.raises(ReportError, match="other const"):
        check_report(report, [one])
    # A JSON Schema const compares numbers by value.
    report["points"][0]["const"] = 1.0
    assert check_report(report, [one]).verified == 1


def test_failed_and_rejected_points_are_not_verified():
    failed = {"read": "exception", "exceptionCode": 2}
    result = check_report(
        report_of(
            METER,
            "code",
            "voltage",
            "current",
            voltage={"expected": "rejected"},
            current=failed,
        ),
        [METER],
    )
    assert (result.verified, result.readings) == (0, 2)
    assert result.rejected == ("voltage",)


def test_points_and_numbers_come_from_the_receivers_model():
    renamed = thing_model(id=(0, None, 137), u1=(1, None), extra=(2, "current/l1"))
    report = report_of(renamed, "id", "u1", u1={"expected": "rejected"})
    result = check_report(report, [METER])
    assert (result.verified, result.readings, result.points) == (0, 2, 4)
    assert result.rejected == ("voltage",)


def test_points_with_one_mapping_are_all_read_by_one_entry():
    twice = thing_model(total=(1, "energy/total"), copy=(1, "energy/import"))
    result = check_report(report_of(twice, "total"), [twice])
    assert (result.verified, result.readings, result.points) == (2, 2, 2)


def test_an_entry_belongs_to_the_point_of_its_name():
    twice = thing_model(total=(1, "energy/total"), copy=(1, "energy/import"))
    report = report_of(twice, "total", "copy", copy={"expected": "rejected"})
    result = check_report(report, [twice])
    assert (result.verified, result.rejected) == (1, ("copy",))


def test_a_group_of_numbered_readings_counts_once():
    inverter = thing_model(
        a=(1, "pv-voltage/mppt-1"),
        b=(2, "pv-voltage/mppt-2"),
        c=(3, "pv-voltage/mppt-3"),
        d=(4, "pv-voltage/mppt"),
    )
    failed = {"read": "exception", "exceptionCode": 2}
    one = check_report(report_of(inverter, "b", "c", c=failed), [inverter])
    assert (one.verified, one.readings, one.points) == (1, 2, 4)
    wrong = {"expected": "rejected"}
    result = check_report(report_of(inverter, "a", "b", b=wrong), [inverter])
    assert (result.verified, result.rejected) == (0, ("b",))


SMALL = thing_model("default", voltage=(1, "voltage/l1-n"))
LARGE = thing_model("large", voltage=(1, "voltage/l1-n"), current=(2, "current/l1"))


@pytest.mark.parametrize(
    ("read_with", "models", "chosen"),
    [
        (LARGE, [SMALL, LARGE], LARGE),
        (SMALL, [LARGE, SMALL], SMALL),
        # No model has the report's SHA-256: the first that fits.
        (thing_model("mine", u=(1, None)), [SMALL, LARGE], SMALL),
        (thing_model("mine", u=(1, None)), [LARGE, SMALL], LARGE),
    ],
    ids=["larger", "default", "neither-default-first", "neither-larger-first"],
)
def test_the_order_decides_only_without_an_equal_sha256(read_with, models, chosen):
    name = next(iter(point_fingerprints(read_with)))
    assert check_report(report_of(read_with, name), models).model == chosen


def test_an_equal_sha256_does_not_make_a_model_fit():
    report = report_of(LARGE, "current")
    report["model"]["sha256"] = sha256(SMALL).hexdigest()
    assert check_report(report, [SMALL, LARGE]).model == LARGE


def test_points_spread_over_two_models_are_refused():
    other = thing_model("other", power=(3, "power/total"))
    report = report_of(LARGE, "current")
    report["points"] += report_of(other, "power")["points"]
    with pytest.raises(ReportError) as refusal:
        check_report(report, [LARGE, other])
    assert "models[0]: no point for report point power" in str(refusal.value)
    assert "models[1]: no point for report point current" in str(refusal.value)


def test_a_product_without_thing_models_fits_nothing():
    with pytest.raises(ReportError, match="no Thing Model"):
        check_report(report_of(METER, "code"), [])


def test_an_invalid_report_is_refused():
    report = report_of(METER, "code")
    report["reportVersion"] = 5
    with pytest.raises(ReportError, match="read the device again"):
        check_report(report, [METER])


@pytest.mark.parametrize(
    "stale",
    [METER.replace(b'"modpoll:version": "1.0"', b'"modpoll:version": "0.2"'), b"{"],
)
def test_a_thing_model_that_is_not_valid_does_not_fit(stale):
    report = report_of(METER, "code", "voltage")
    assert check_report(report, [stale, METER]).model == METER
    with pytest.raises(ReportError, match=r"models\[0\]: not a valid Thing Model"):
        check_report(report, [stale])
