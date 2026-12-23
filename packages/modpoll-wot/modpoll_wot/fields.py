"""Which fields a document may use, and the one place for remarks, ``modpoll:info``."""

import json

from .acquisition import AcquisitionError
from .readings import project_types
from .validation import json_pointer

INFO = "modpoll:info"
MAX_INFO_BYTES = 16384
ROOT_FIELDS = ("modpoll:version", "modpoll:acquisition", INFO)
RESERVED = ("modpoll:valueOffset", "modpoll:multiplierRegister", "modpoll:invalidValues")
# Codecs of profile 0.2 that are no longer part of the format.
REMOVED_CODECS = ("bool", "bool8", "bool16")
# Fields whose keys are names chosen by the author, not fields.
NAME_MAPS = ("properties", "securityDefinitions", "schemaDefinitions", "uriVariables")


def _refuse_reserved(key, path):
    if key in RESERVED:
        raise AcquisitionError(
            f"{path}{json_pointer(key)}: reserved for a later version of the format"
        )


def _check_nested(value, path):
    """Refuse imports and project and Modbus fields and tags in ``value``, at any depth."""
    if isinstance(value, list):
        for index, item in enumerate(value):
            _check_nested(item, f"{path}/{index}")
    if not isinstance(value, dict):
        return
    for key, item in value.items():
        place = path + json_pointer(key)
        _refuse_reserved(key, path)
        if key == "tm:ref":
            raise AcquisitionError(
                f"{place}: imports are not supported; write the imported fields here"
            )
        if key.startswith(("modpoll:", "modv:")):
            raise AcquisitionError(
                f"{place}: unsupported field outside Forms and read blocks"
            )
        if key == "@type" and project_types(item):
            raise AcquisitionError(f"{place}: only a property may have a modpoll: tag")
        if key in NAME_MAPS and isinstance(item, dict):
            for name, entry in item.items():
                _check_nested(entry, place + json_pointer(name))
        else:
            _check_nested(item, place)


def _check_info(info):
    if not isinstance(info, dict):
        raise AcquisitionError(f"/{INFO}: expected an object")
    # A lone surrogate is valid JSON; "surrogatepass" counts it as three bytes.
    size = len(
        json.dumps(info, separators=(",", ":"), ensure_ascii=False).encode(
            "utf-8", "surrogatepass"
        )
    )
    if size > MAX_INFO_BYTES:
        raise AcquisitionError(
            f"/{INFO}: larger than {MAX_INFO_BYTES} bytes as compact JSON ({size})"
        )


def _check_reserved(objects, path):
    """Refuse the reserved names in a list of Forms or read blocks."""
    for index, item in enumerate(objects if isinstance(objects, list) else []):
        for key in item if isinstance(item, dict) else []:
            _refuse_reserved(key, f"{path}/{index}")


def _check_codecs(forms, path):
    """Refuse the removed codecs with their replacement."""
    for index, form in enumerate(forms if isinstance(forms, list) else []):
        codec = form.get("modpoll:codec") if isinstance(form, dict) else None
        if codec in REMOVED_CODECS:
            raise AcquisitionError(
                f"{path}/{index}/modpoll:codec: {codec} was removed; "
                "use one modpoll:bit point for each bit"
            )


def check_fields(document):
    """Check the fields of a document that matches its W3C schema.

    The extension schema refuses the unknown fields of Forms and read blocks. Here are the
    rules it cannot express: reserved names, imports, removed codecs, fields in every other
    place, and remarks.
    """
    if INFO in document:
        _check_info(document[INFO])
    _check_reserved(document.get("modpoll:acquisition"), "/modpoll:acquisition")
    properties = document.get("properties", {})
    root = {
        key: value
        for key, value in document.items()
        if key not in (*ROOT_FIELDS, "properties")
    }
    _check_nested(root, "")
    for name, prop in properties.items():
        path = json_pointer("properties", name)
        _check_reserved(prop.get("forms"), f"{path}/forms")
        _check_codecs(prop.get("forms"), f"{path}/forms")
        rest = {key: value for key, value in prop.items() if key not in ("forms", "@type")}
        _check_nested(rest, path)
