"""Acceptance vectors: documents another implementation must accept as well."""

from copy import deepcopy
from dataclasses import asdict
import json
from pathlib import Path

import pytest

from modpoll_wot import (
    AcquisitionError,
    export_td,
    instantiate,
    loads_model,
    model_fingerprint,
    point_fingerprints,
    reading_tags,
)
from test_rejections import patched

FIXTURES = Path(__file__).parent / "fixtures"
VECTORS = json.loads((FIXTURES / "conformance.acceptances.json").read_bytes())
MODEL = json.loads((FIXTURES / VECTORS["model"]).read_bytes())
FINGERPRINTS = json.loads((FIXTURES / VECTORS["fingerprints"]).read_bytes())


@pytest.mark.parametrize(
    "vector", VECTORS["vectors"], ids=[vector["case"] for vector in VECTORS["vectors"]]
)
def test_each_vector_is_accepted_with_its_fingerprints_and_tags(vector):
    document = patched(MODEL, vector["patch"])
    source = deepcopy(document)
    points = {
        name: point["fingerprint"] for name, point in FINGERPRINTS["points"].items()
    } | vector.get("points", {})
    points = {name: value for name, value in points.items() if value is not None}

    assert loads_model(json.dumps(document)).groups
    exported = export_td(document, host="device.example")
    # The exported TD is accepted too, and says the same as its source.
    for accepted in (document, exported):
        assert model_fingerprint(accepted) == vector.get(
            "fingerprint", FINGERPRINTS["fingerprint"]
        )
        assert point_fingerprints(accepted) == points
        assert {
            name: asdict(tag) for name, tag in reading_tags(accepted).items()
        } == vector.get("readings", {})
        assert accepted.get("modpoll:info") == source.get("modpoll:info")
    assert document == source


def test_an_exported_info_is_a_copy():
    document = patched(MODEL, [{"op": "add", "path": "/modpoll:info", "value": {"a": []}}])
    export_td(document, host="device.example")["modpoll:info"]["a"].append(1)
    assert document["modpoll:info"] == {"a": []}


def test_a_placeholder_in_info_does_not_use_a_parameter():
    document = patched(
        MODEL, [{"op": "add", "path": "/modpoll:info", "value": {"site": "{{SITE}}"}}]
    )
    with pytest.raises(AcquisitionError, match="unused TM parameters"):
        instantiate(document, parameters={"SITE": "A"})


def test_the_checks_of_a_whole_document_apply_inside_info():
    text = json.dumps({**MODEL, "modpoll:info": {"key": "INSERT"}})
    for value, message in (
        ('1, "key": 2', "duplicate JSON key"),
        ("NaN", "invalid JSON number"),
        ("[" * 70 + "]" * 70, "nesting"),
    ):
        with pytest.raises(AcquisitionError, match=message):
            loads_model(text.replace('"INSERT"', value))


def test_an_unknown_field_from_a_parameter_is_refused():
    document = patched(MODEL, [{"op": "add", "path": "/installation", "value": "{{SITE}}"}])
    with pytest.raises(AcquisitionError, match="^/installation/modpoll:remark: "):
        instantiate(document, parameters={"SITE": {"modpoll:remark": 1}})


def test_the_vectors_reach_the_exact_limits():
    by_case = {vector["case"]: vector["patch"] for vector in VECTORS["vectors"]}
    info = by_case["info-largest"][0]["value"]
    size = len(json.dumps(info, separators=(",", ":"), ensure_ascii=False).encode())
    assert size == 16384
    name = by_case["name-128-code-points"][1]["value"]
    assert (len(name), len(name.encode("utf-16-le")) // 2) == (128, 256)
