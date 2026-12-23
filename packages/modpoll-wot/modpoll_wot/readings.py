"""Reading tags: the ``@type`` value that says which common reading a property holds."""

from dataclasses import dataclass
import re

from .acquisition import AcquisitionError

TAG_PREFIX = "modpoll:reading/"
MAX_PARTS = 8
MAX_LENGTH = 128
MAX_CHANNEL = 999999
_READING = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*(/[a-z0-9]+(-[a-z0-9]+)*)*")
_NUMBERED = re.compile(r"(.*)-([0-9]+)")


@dataclass(frozen=True)
class ReadingTag:
    """A parsed reading tag.

    ``reading`` is the whole name, such as ``pv-voltage/mppt-3``. For a numbered reading,
    ``group`` is the name without the number (``pv-voltage/mppt``) and ``channel`` is the
    number; otherwise both are None.
    """

    reading: str
    group: str | None = None
    channel: int | None = None


def project_types(value):
    """Return the values of an ``@type`` field that start with ``modpoll:``."""
    types = value if isinstance(value, list) else [value]
    return [
        item for item in types if isinstance(item, str) and item.startswith("modpoll:")
    ]


def _parse_tag(tag, path):
    reading = tag.removeprefix(TAG_PREFIX)
    if (
        not tag.startswith(TAG_PREFIX)
        or not _READING.fullmatch(reading)
        or len(reading) > MAX_LENGTH
        or reading.count("/") >= MAX_PARTS
    ):
        raise AcquisitionError(
            f"{path}: {tag!r} is not a reading tag; expected {TAG_PREFIX} and 1 to "
            f"{MAX_PARTS} parts separated by '/', at most {MAX_LENGTH} characters, each "
            "of lower-case letters and digits with single hyphens inside"
        )
    numbered = _NUMBERED.fullmatch(reading)
    if numbered is None:
        return ReadingTag(reading)
    group, digits = numbered.groups()
    if (len(digits) > 1 and digits[0] == "0") or len(digits) > len(str(MAX_CHANNEL)):
        raise AcquisitionError(
            f"{path}: {tag!r} has an invalid channel number; expected 0 to "
            f"{MAX_CHANNEL} without leading zeros"
        )
    return ReadingTag(reading, group, int(digits))


def parse_reading_tags(properties):
    """Return the tag of each tagged property, or refuse a wrong or repeated one."""
    tags, holders = {}, {}
    for name, prop in properties.items():
        values = project_types(prop.get("@type", []))
        if not values:
            continue
        path = f"/properties/{name}/@type"
        parsed = [_parse_tag(value, path) for value in values]
        if len(parsed) > 1:
            raise AcquisitionError(f"{path}: more than one reading tag")
        tag = parsed[0]
        if tag.reading in holders:
            raise AcquisitionError(
                f"{path}: {tag.reading!r} is already tagged on property "
                f"{holders[tag.reading]}"
            )
        holders[tag.reading] = name
        tags[name] = tag
    return tags
