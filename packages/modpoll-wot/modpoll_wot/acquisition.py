"""Execution plan types and member validation of the executable profile."""

from dataclasses import dataclass
from decimal import Decimal
import re


# The identifiers of the executable profile: the value of modpoll:version and the address
# that @context binds to the modpoll prefix.
PROFILE_VERSION = "1.0"
NAMESPACE = "https://w3id.org/modpoll/vocab#"


class AcquisitionError(ValueError):
    """Invalid or unsupported executable configuration."""


ENTITIES = {
    "Coil": "coil",
    "DiscreteInput": "discrete_input",
    "InputRegister": "input_register",
    "HoldingRegister": "holding_register",
}
WIDTHS = {
    "int16": 1,
    "uint16": 1,
    "float16": 1,
    "int32": 2,
    "uint32": 2,
    "float32": 2,
    "int64": 4,
    "uint64": 4,
    "float64": 4,
    "bool": 1,
    # The CSV loader of modpoll still has these two; the profile does not.
    "bool8": 1,
    "bool16": 2,
}


@dataclass(frozen=True)
class Member:
    property: str
    offset: int
    data_type: str
    bit: int | None = None
    multiplier: Decimal | None = None
    readable: bool = True
    writable: bool = False
    unit: str | None = None
    byte_order: str | None = None
    physical_bits: bool = False
    bit_count: int | None = None
    scalar: bool = False

    @property
    def width(self):
        return type_width(self.data_type)


@dataclass(frozen=True)
class Group:
    table: str
    start: int
    quantity: int
    # Always "BE_BE": byte and word order are per member (Member.byte_order). Kept until the
    # next breaking release, which removes it together with modpoll's last reader.
    byte_order: str
    members: tuple[Member, ...]


def type_width(dtype, *, bit_table=False):
    if dtype in WIDTHS:
        width = WIDTHS[dtype]
        return width * 2 if bit_table and not dtype.startswith("bool") else width
    if re.fullmatch(r"string[1-9][0-9]{0,3}", dtype):
        length = int(dtype[6:])
        return length if bit_table else (length + 1) // 2
    raise AcquisitionError(f"unsupported data type: {dtype}")


MULTIPLIER = re.compile(r"([+-]?)([0-9]*)(?:\.([0-9]*))?(?:[eE]([+-]?[0-9]+))?")
MAX_MULTIPLIER_NUMBER = 2**53 - 1
MAX_MULTIPLIER_DIGITS = 15
MAX_MULTIPLIER_EXPONENT = 30


def multiplier_text(value):
    """Return the canonical plain decimal of a multiplier, or refuse the value.

    Works on the digits as written, so no float or decimal context can round them.
    """
    if not isinstance(value, str):
        if abs(value) > MAX_MULTIPLIER_NUMBER:
            raise AcquisitionError(
                "a JSON number may be at most 2^53 - 1; write it as a decimal string"
            )
        # The shortest decimal that gives the same double, as in JavaScript.
        value = str(value)
    match = MULTIPLIER.fullmatch(value)
    if match is None or not (match[2] or match[3]):
        raise AcquisitionError("expected a decimal number")
    sign, whole, fraction, power = match.groups(default="")
    written = (whole + fraction).lstrip("0")
    digits = written.rstrip("0")
    if not digits:
        return "0"
    if len(digits) > MAX_MULTIPLIER_DIGITS:
        raise AcquisitionError(
            f"more than {MAX_MULTIPLIER_DIGITS} significant digits"
        )
    limit = MAX_MULTIPLIER_EXPONENT
    # Ten digits of an exponent are enough: a document has at most 2^20 bytes to balance them.
    exponent = int(power.lstrip("+-0")[:10] or "0") * (-1 if power[:1] == "-" else 1)
    # The value is 0.<digits> times ten to the power of point.
    point = exponent + len(written) - len(fraction)
    if not (-limit < point <= limit or (point == limit + 1 and digits == "1")):
        raise AcquisitionError(f"expected zero or a magnitude from 1e-{limit} to 1e{limit}")
    if point <= 0:
        text = "0." + "0" * -point + digits
    elif point >= len(digits):
        text = digits.ljust(point, "0")
    else:
        text = f"{digits[:point]}.{digits[point:]}"
    return "-" + text if sign == "-" else text


def _schema_type(prop, dtype, bit, multiplier, path):
    actual = prop.get("type")
    if dtype.startswith("string"):
        valid = actual == "string"
        if multiplier is not None:
            raise AcquisitionError(f"{path}: strings cannot have a multiplier")
    elif dtype.startswith("bool"):
        valid = (
            actual == "boolean"
            if bit is not None
            else (
                actual == "array"
                and isinstance(prop.get("items"), dict)
                and prop["items"].get("type") == "boolean"
            )
        )
        if multiplier is not None:
            raise AcquisitionError(f"{path}: bit values cannot have a multiplier")
    else:
        valid = actual in ("integer", "number")
        if dtype.startswith("float") or (
            multiplier is not None and multiplier != multiplier.to_integral_value()
        ):
            valid = actual == "number"
    if not valid:
        raise AcquisitionError(
            f"{path}: property type disagrees with decoded type/transform"
        )


def validate_member(
    name, prop, dtype, *, entity, bit, multiplier, endian, scalar, count, path
):
    """Validate decoded property semantics directly, without a legacy document."""
    bits = entity in ("Coil", "DiscreteInput")
    if bit is not None and (bits or dtype != "bool"):
        raise AcquisitionError(f"{path}: register bit selector requires register bool")
    for flag in ("readOnly", "writeOnly"):
        if flag in prop and type(prop[flag]) is not bool:
            raise AcquisitionError(f"{path}: invalid {flag}")
    if prop.get("readOnly") and prop.get("writeOnly"):
        raise AcquisitionError(f"{path}: conflicting access flags")
    readable = not prop.get("writeOnly", False)
    writable = not prop.get("readOnly", False)
    if entity in ("DiscreteInput", "InputRegister") and writable:
        raise AcquisitionError(f"{path}: read-only table requires readOnly")
    if multiplier is not None:
        multiplier = Decimal(multiplier_text(multiplier))
    if not scalar:
        _schema_type(prop, dtype, bit, multiplier, path)
    return Member(
        name,
        0,
        dtype,
        bit,
        multiplier,
        readable,
        writable,
        prop.get("unit"),
        ("BE" if endian[0] else "LE") + "_" + ("BE" if endian[1] else "LE"),
        bits,
        count if bits else None,
        scalar,
    )


def parse_acquisition(document) -> tuple[Group, ...]:
    """Return the groups of a fully validated executable profile document."""
    from .loading import parse_model

    return parse_model(document).groups
