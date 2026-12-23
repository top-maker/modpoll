"""Point fingerprints and hardware verification reports."""

from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from hashlib import sha256
from importlib.resources import files
import json

from jsonschema import Draft202012Validator

from .acquisition import AcquisitionError, decimal_text
from .loading import _loads_document
from .profile import instantiate
from .readings import ReadingTag, parse_reading_tags
from .validation import json_pointer

FINGERPRINT_VERSION = "pf1"
MODEL_FINGERPRINT_VERSION = "mf1"
# The only verification report schema that validate_report accepts.
REPORT_VERSION = 6
IDENTITY_RESULTS = ("match", "mismatch")
# Form fields that decide which bytes are read and how they become a value.
OPTIONAL_FIELDS = (
    "modpoll:codec",
    "modpoll:bit",
    "modpoll:multiplier",
    "modpoll:valueOffset",
    "modpoll:bitPacking",
)


class ReportError(ValueError):
    """A verification report is invalid or disagrees with its model."""


def _document(model):
    if isinstance(model, (bytes, bytearray)):
        return _loads_document(bytes(model))
    return model


def _readable_form(prop):
    for form in prop["forms"]:
        ops = form["op"] if isinstance(form["op"], list) else [form["op"]]
        if "readproperty" in ops:
            return form
    return None


def canonical_point(prop):
    """Return the canonical read mapping of one effective property, or None."""
    form = _readable_form(prop)
    if form is None:
        return None
    raw = form["modv:type"]
    point = {
        "type": prop["type"],
        "modv:entity": form["modv:entity"],
        "modv:address": form["modv:address"],
        "modv:quantity": form["modv:quantity"],
        "modv:type": raw,
        "modv:mostSignificantByte": form.get("modv:mostSignificantByte", True),
        "modv:mostSignificantWord": form.get("modv:mostSignificantWord", True),
    }
    for key in OPTIONAL_FIELDS:
        if key in form:
            point[key] = form[key]
    if "modpoll:multiplier" in point:
        point["modpoll:multiplier"] = decimal_text(point["modpoll:multiplier"])
    if "modpoll:valueOffset" in point:
        offset = decimal_text(point.pop("modpoll:valueOffset"))
        if offset != "0":
            point["modpoll:valueOffset"] = offset
    if raw == "xsd:string":
        bits = form["modv:entity"] in ("Coil", "DiscreteInput")
        quantity = form["modv:quantity"]
        point["modpoll:byteLength"] = form.get(
            "modpoll:byteLength", quantity // 8 if bits else quantity * 2
        )
    return point


def fingerprint(point):
    """Hash a canonical point mapping into a versioned fingerprint."""
    encoded = json.dumps(
        point, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return f"{FINGERPRINT_VERSION}:{sha256(encoded).hexdigest()}"


def point_fingerprints(model) -> dict[str, str]:
    """Return fingerprints of the readable points of a TM or TD.

    ``model`` is a parsed document or its exact bytes. Instance data such as
    the endpoint, Unit ID, property names and descriptions do not contribute.
    """
    try:
        _, effective = instantiate(_document(model))
    except (TypeError, RecursionError) as exc:
        raise AcquisitionError(str(exc)) from exc
    result = {}
    for name, prop in effective["properties"].items():
        point = canonical_point(prop)
        if point is not None:
            result[name] = fingerprint(point)
    return result


def combine_fingerprints(fingerprints) -> str:
    """Hash a collection of point fingerprints into a model fingerprint."""
    encoded = json.dumps(sorted(set(fingerprints)), separators=(",", ":")).encode()
    return f"{MODEL_FINGERPRINT_VERSION}:{sha256(encoded).hexdigest()}"


def identity_constants(model) -> dict[str, object]:
    """Return the expected value of each readable point whose DataSchema declares ``const``.

    These are identity points, such as a meter code or a module name: a tool
    compares the value it reads with the constant and reports only whether
    they match. ``const`` does not contribute to point or model fingerprints.
    """
    try:
        _, effective = instantiate(_document(model))
    except (TypeError, RecursionError) as exc:
        raise AcquisitionError(str(exc)) from exc
    return {
        name: prop["const"]
        for name, prop in effective["properties"].items()
        if "const" in prop and canonical_point(prop) is not None
    }


def reading_tags(model) -> dict[str, ReadingTag]:
    """Return the reading tag of each readable point of a TM or TD that has one."""
    try:
        _, effective = instantiate(_document(model))
    except (TypeError, RecursionError) as exc:
        raise AcquisitionError(str(exc)) from exc
    properties = effective["properties"]
    return {
        name: tag
        for name, tag in parse_reading_tags(properties).items()
        if canonical_point(properties[name]) is not None
    }


def identity_result(expected, value) -> str:
    """Compare a decoded value with an identity point's ``const``: ``match`` or ``mismatch``.

    Equality follows JSON Schema ``const``: numbers compare by value (137 equals
    137.0), booleans never equal numbers, and strings compare exactly.
    """
    valid = Draft202012Validator({"const": expected}).is_valid(value)
    return "match" if valid else "mismatch"


def model_fingerprint(model) -> str:
    """Return the fingerprint of the set of readable point mappings of a model.

    Cosmetic edits, renames and instance data keep the fingerprint, so an
    unmodified fork shares it with its parent.
    """
    return combine_fingerprints(point_fingerprints(model).values())


@lru_cache(maxsize=1)
def _report_validator():
    schema = json.loads(
        files("modpoll_wot")
        .joinpath("schemas", f"verification-report-{REPORT_VERSION}.json")
        .read_text(encoding="utf-8")
    )
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def validate_report(report, *, model: bytes | None = None):
    """Validate a verification report (schema 6), optionally against its exact TM bytes.

    With the model, the report must carry ``identity`` and ``const`` exactly for
    the successfully read points whose DataSchema declares ``const``, and
    ``const`` must be that constant.
    """
    version = report.get("reportVersion") if isinstance(report, dict) else None
    if version != REPORT_VERSION:
        if isinstance(version, int) and 0 < version < REPORT_VERSION:
            raise ReportError(
                f"/reportVersion: report version {version} is no longer accepted; "
                f"read the device again to write a version {REPORT_VERSION} report"
            )
        raise ReportError(f"/reportVersion: unsupported report version {version!r}")
    error = next(_report_validator().iter_errors(report), None)
    if error is not None:
        path = json_pointer(*error.absolute_path) or "/"
        raise ReportError(f"{path}: {error.message}")
    try:
        date.fromisoformat(report["date"])
    except ValueError:
        raise ReportError(f"/date: {report['date']!r} is not a calendar date") from None
    names = [point["property"] for point in report["points"]]
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        raise ReportError(f"/points: duplicate properties {duplicates}")
    if model is None:
        return
    if sha256(model).hexdigest() != report["model"]["sha256"]:
        raise ReportError("/model/sha256: does not match the model bytes")
    expected = point_fingerprints(model)
    if combine_fingerprints(expected.values()) != report["model"]["fingerprint"]:
        raise ReportError("/model/fingerprint: does not match the model")
    for index, point in enumerate(report["points"]):
        actual = expected.get(point["property"])
        if actual is None:
            raise ReportError(
                f"/points/{index}: no readable property {point['property']}"
            )
        if actual != point["fingerprint"]:
            raise ReportError(f"/points/{index}/fingerprint: does not match the model")
    constants = identity_constants(model)
    for index, point in enumerate(report["points"]):
        declared = point["property"] in constants
        if "identity" in point and not declared:
            raise ReportError(
                f"/points/{index}/identity: {point['property']} declares no const"
            )
        if declared and point["read"] == "ok" and "identity" not in point:
            raise ReportError(
                f"/points/{index}: identity is required for a read of a const point"
            )
        if (
            "const" in point
            and identity_result(constants[point["property"]], point["const"]) != "match"
        ):
            raise ReportError(
                f"/points/{index}/const: is not the const of {point['property']}"
            )


@dataclass(frozen=True)
class ReportCheck:
    """What a report verifies of the Thing Model that it fits.

    ``model`` is that Thing Model, as given. ``verified`` of its ``readings``
    common readings are verified, ``points`` is the number of its readable
    points, and ``rejected`` names the points whose value the user rejected.
    Names and numbers are those of ``model``, not of the report.
    """

    model: bytes
    verified: int
    readings: int
    points: int
    rejected: tuple[str, ...]


def _entries_by_point(report, prints):
    """Return the report entries that each readable point of a model is read by.

    Entries and points are matched by fingerprint: names are the reporter's. An
    entry whose name is a point of the model with that fingerprint belongs to it,
    so two points with one mapping keep their own entries.
    """
    own, shared = {}, {}
    for entry in report["points"]:
        if prints.get(entry["property"]) == entry["fingerprint"]:
            own[entry["property"]] = [entry]
        shared.setdefault(entry["fingerprint"], []).append(entry)
    return {name: own.get(name) or shared.get(prints[name], []) for name in prints}


def _refusal(report, model):
    """Return why a report does not fit a Thing Model, or None."""
    try:
        prints = point_fingerprints(model)
    except (ValueError, RecursionError) as exc:
        return f"not a valid Thing Model: {exc}"
    known = set(prints.values())
    for entry in report["points"]:
        if entry["fingerprint"] not in known:
            return f"no point for report point {entry['property']}"
    entries = _entries_by_point(report, prints)
    for name, const in identity_constants(model).items():
        if not entries[name]:
            return f"identity point {name} is not in the report"
        compared = [entry for entry in entries[name] if "identity" in entry]
        if not compared or any(entry["identity"] != "match" for entry in compared):
            return f"identity point {name} has no match"
        if any(identity_result(const, e["const"]) != "match" for e in compared):
            return f"identity point {name} was compared with another const"
    return None


def check_report(report, models) -> ReportCheck:
    """Compare a verification report with the Thing Models of one product.

    ``models`` holds the exact bytes of each Thing Model, the default one first.
    A model fits when it has every fingerprint of the report and each of its
    identity points is in the report with ``match`` and the same ``const``. Of
    several, the one with the report's SHA-256 is taken, or else the first.
    Raise ``ReportError`` with the reason when the report is invalid or fits none.

    The result does not prove anything about a point that the report does not
    list, nor that a device was read.
    """
    validate_report(report)
    models = list(models)
    if not models:
        raise ReportError("no Thing Model to compare the report with")
    reasons = [_refusal(report, model) for model in models]
    fitting = [model for model, reason in zip(models, reasons) if reason is None]
    if not fitting:
        raise ReportError(
            "no Thing Model fits the report: "
            + "; ".join(f"models[{i}]: {reason}" for i, reason in enumerate(reasons))
        )
    model = next(
        (m for m in fitting if sha256(m).hexdigest() == report["model"]["sha256"]),
        fitting[0],
    )
    prints = point_fingerprints(model)
    entries = _entries_by_point(report, prints)
    rejected = tuple(
        name
        for name in prints
        if any(entry["expected"] == "rejected" for entry in entries[name])
    )
    # A reading, or the numbered readings of one group, with the points that hold it.
    readings = {}
    for name, tag in reading_tags(model).items():
        key = (tag.group is not None, tag.group or tag.reading)
        readings.setdefault(key, []).append(name)
    verified = sum(
        any(entry["read"] == "ok" for name in names for entry in entries[name])
        and not any(name in rejected for name in names)
        for names in readings.values()
    )
    return ReportCheck(model, verified, len(readings), len(prints), rejected)
