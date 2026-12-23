"""Documents that carry the identifiers of profile 0.2 are refused with the way to migrate."""

from pathlib import Path

import pytest

from modpoll_wot import (
    NAMESPACE,
    PROFILE_VERSION,
    AcquisitionError,
    load_model,
    model_fingerprint,
    point_fingerprints,
)
from modpoll_wot.__main__ import main

CURRENT = (Path(__file__).parent / "fixtures/modsim.tm.json").read_text()
OLD_VERSION = '"modpoll:version": "0.2"'
OLD_NAMESPACE = "https://top-maker.github.io/modpoll/vocab/wot-modbus#"
# The two replacements exactly as a user has to type them.
NEW_VERSION = '"modpoll:version": "1.0"'
NEW_NAMESPACE = "https://w3id.org/modpoll/vocab#"


def test_the_constants_name_profile_1_0():
    assert PROFILE_VERSION == "1.0"
    assert NAMESPACE == NEW_NAMESPACE


@pytest.mark.parametrize(
    "replacements",
    [
        [(NEW_VERSION, OLD_VERSION), (NEW_NAMESPACE, OLD_NAMESPACE)],
        [(NEW_VERSION, OLD_VERSION)],
        [(NEW_NAMESPACE, OLD_NAMESPACE)],
    ],
    ids=["both", "version", "namespace"],
)
def test_an_old_document_is_refused_with_both_replacements(
    tmp_path, capsys, monkeypatch, replacements
):
    old = CURRENT
    for new, previous in replacements:
        assert new in old
        old = old.replace(new, previous)
    path = tmp_path / "device.tm.json"
    path.write_text(old)

    with pytest.raises(AcquisitionError) as refusal:
        load_model(path)
    monkeypatch.setattr("sys.argv", ["modpoll-wot", "validate", str(path), "--profile"])
    assert main() != 0
    for message in (str(refusal.value), capsys.readouterr().err):
        assert NEW_VERSION in message
        assert NEW_NAMESPACE in message
        assert "@context" in message
        assert "nothing else has to change unless the document uses a removed codec" in message

    # Making the two replacements is enough, and no fingerprint changes.
    migrated = old.replace(OLD_VERSION, NEW_VERSION).replace(OLD_NAMESPACE, NEW_NAMESPACE)
    assert migrated == CURRENT
    path.write_text(migrated)
    load_model(path)
    assert model_fingerprint(path.read_bytes()) == model_fingerprint(CURRENT.encode())
    assert point_fingerprints(path.read_bytes()) == point_fingerprints(CURRENT.encode())
