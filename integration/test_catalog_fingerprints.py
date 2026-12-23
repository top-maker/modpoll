"""Every Thing Model of the public catalog keeps its fingerprints under profile 1.0.

catalog-fingerprints.json pins one catalog commit, the hash of each of its Thing Models and
the fingerprints that modpoll-wot 0.7.0a4 computed for them as published, with the
identifiers of profile 0.2. The test needs the network.
"""

from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path

from conftest import ROOT
from modpoll_wot import load_model, model_fingerprint, point_fingerprints

EXPECTED = Path(__file__).with_name("catalog-fingerprints.json")


def test_the_catalog_models_keep_their_fingerprints(tmp_path):
    spec = spec_from_file_location(
        "fetch_models", ROOT / "packages/modsim/tools/fetch-models.py"
    )
    fetch_models = module_from_spec(spec)
    spec.loader.exec_module(fetch_models)
    expected = json.loads(EXPECTED.read_text())["models"]
    assert len(expected) == 12
    assert sum(len(model["points"]) for model in expected.values()) == 525
    # Verifies each pinned hash, then replaces the two identifiers and nothing else.
    fetch_models.fetch(EXPECTED, tmp_path)

    actual = {}
    for path in expected:
        payload = (tmp_path / path).read_bytes()
        load_model(tmp_path / path)
        actual[path] = {
            "model": model_fingerprint(payload),
            "points": point_fingerprints(payload),
        }
    assert actual == expected
