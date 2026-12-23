"""Rejection vectors: documents another implementation must refuse as well."""

from copy import deepcopy
import json
from pathlib import Path
import re

import pytest

from modpoll_wot import AcquisitionError
from modpoll_wot.profile import instantiate
from modpoll_wot.validation import ModelValidationError

FIXTURES = Path(__file__).parent / "fixtures"
VECTORS = json.loads((FIXTURES / "conformance.rejections.json").read_bytes())
MODEL = json.loads((FIXTURES / VECTORS["model"]).read_bytes())
# What the loader answers for each rule. A vector that is refused for another reason than its
# own rule would stop testing that rule, so the answer is part of the check.
ANSWERS = {
    "profile-version": "unsupported executable profile",
    "old-version": "identifier of profile 0.2",
    "old-namespace": "identifier of profile 0.2",
    "document-kind": "'href' is a required property",
    "placeholder-unbound": "unbound TM placeholder",
    "placeholder-malformed": "malformed TM placeholder",
    "title-blank": "title cannot be empty",
    "security-scheme": "supports only nosec",
    "security-undefined": "is not in securityDefinitions",
    "root-feature": "unsupported executable profile feature",
    "import": "imports are not supported",
    "root-modbus-field": "field outside Forms and read blocks",
    "root-project-extension": "field outside Forms and read blocks",
    "vocabulary-alias": "unsupported fixed vocabulary aliases",
    "property-protocol-metadata": "field outside Forms and read blocks",
    "href-invalid": "invalid concrete Modbus TCP href",
    "href-disagrees": "href disagrees with",
    "unit-id-inconsistent": "inconsistent Unit IDs",
    "span": "invalid Modbus span",
    "codec": "unsupported or redundant codec",
    "removed-codec": "one modpoll:bit point for each bit",
    "bit-raw-type": "bit extraction requires a register unsignedShort",
    "boolean-property": "invalid boolean property",
    "boolean-scalar-quantity": "scalar boolean requires quantity 1",
    "boolean-multiplier": "booleans cannot be multiplied",
    "raw-type-missing": "unsupported or missing raw type",
    "byte-length-not-string": "byteLength only applies to strings",
    "bit-packing-missing": "requires explicit legacy-msb packing",
    "bit-packing-misplaced": "bitPacking is only for",
    "quantity-width": "quantity disagrees with raw codec width",
    "media-type": "binary media parameter",
    "operation": "ambiguous or invalid operation",
    "forms-disagree": "read/write Forms disagree",
    "forms-cover-access": "Forms must cover property access",
    "read-only-table": "read-only table requires readOnly",
    "multiplier": "multiplier",
    "multiplier-digits": "more than 15 significant digits",
    "multiplier-range": "magnitude from 1e-30 to 1e30",
    "multiplier-number": "write it as a decimal string",
    "multiplier-text": "expected a decimal number",
    "offset-not-numeric": "only a numeric point may have an offset",
    "offset-digits": "more than 15 significant digits",
    "offset-range": "magnitude from 1e-30 to 1e30",
    "offset-number": "write it as a decimal string",
    "offset-text": "expected a decimal number",
    "offset-integer": "a property of type integer needs an integral offset",
    "offset-forms": "the read and the write Form need the same offset",
    "property-type": "property type disagrees",
    "group-span": "invalid group span",
    "group-member": "unknown or duplicate member",
    "group-member-span": "member outside group or wrong entity",
    "property-ungrouped": "exactly one acquisition group",
    "unknown-field": "unsupported field",
    "reserved-field": "reserved for a later version",
    "info-object": "/modpoll:info: expected an object",
    "info-size": "/modpoll:info: larger than 16384 bytes",
    "tag-form": "is not a reading tag",
    "tag-channel": "channel number",
    "tag-second": "more than one reading tag",
    "tag-repeated": "already tagged on property u32_be",
    "tag-place": "only a property may have a modpoll: tag",
}


def patched(document, patch):
    """Apply the add, replace and remove operations of a JSON Patch (RFC 6902)."""
    document = deepcopy(document)
    for operation in patch:
        *parents, last = [
            token.replace("~1", "/").replace("~0", "~")
            for token in operation["path"].split("/")[1:]
        ]
        node = document
        for token in parents:
            node = node[int(token)] if isinstance(node, list) else node[token]
        if isinstance(node, list):
            index = int(last)
            if operation["op"] == "add":
                node.insert(index, operation["value"])
            elif operation["op"] == "replace":
                node[index] = operation["value"]
            else:
                del node[index]
        elif operation["op"] == "remove":
            del node[last]
        else:
            assert (last in node) == (operation["op"] == "replace"), operation
            node[last] = operation["value"]
    return document


def test_the_unchanged_model_is_accepted():
    instantiate(deepcopy(MODEL))
    instantiate(deepcopy(MODEL), host="device.example")


# A TCP host binds more placeholders but must never turn a refusal into an acceptance.
@pytest.mark.parametrize(
    "instance", [{}, {"host": "device.example"}], ids=["unbound", "tcp"]
)
@pytest.mark.parametrize(
    "vector",
    VECTORS["vectors"],
    ids=[f"{i}-{vector['rule']}" for i, vector in enumerate(VECTORS["vectors"])],
)
def test_each_vector_is_rejected_by_its_rule(vector, instance):
    document = patched(MODEL, vector["patch"])
    with pytest.raises(AcquisitionError) as refusal:
        instantiate(document, **instance)
    if vector["rule"] == "schema":
        assert isinstance(refusal.value, ModelValidationError)
    else:
        assert ANSWERS[vector["rule"]] in str(refusal.value)
    if "field" in vector:
        assert str(refusal.value).startswith(f"{vector['field']}: ")


def test_every_rule_has_a_vector():
    assert {vector["rule"] for vector in VECTORS["vectors"]} == {*ANSWERS, "schema"}


def unsupported_features():
    """The (rule, field) pairs of the table "Unsupported features" in profile.md."""
    text = (Path(__file__).parents[1] / "profile.md").read_text(encoding="utf-8")
    section = text.split("\n### Unsupported features\n")[1].split("\n#")[0]
    rows = [line.split("|") for line in section.splitlines() if line.startswith("|")][2:]
    return [
        (rule.strip(" `"), field)
        for _, _, fields, rule, _ in rows
        for field in re.findall(r"`([^`]+)`", fields)
    ]


@pytest.mark.parametrize("rule, field", unsupported_features())
def test_every_field_the_profile_calls_unsupported_has_a_vector(rule, field):
    assert any(
        vector["rule"] == rule
        and any(field in operation["path"].split("/") for operation in vector["patch"])
        for vector in VECTORS["vectors"]
    )
