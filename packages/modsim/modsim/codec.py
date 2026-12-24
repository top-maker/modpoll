"""Encode/decode the shared profile's wire mappings without reparsing models."""

import math
import struct
from fractions import Fraction
from functools import cached_property
from typing import Any

from jsonschema import Draft7Validator  # type: ignore[import-untyped]
from modpoll_wot import DataError, exact_raw, exact_value, scaled_raw, scaled_value

FORMATS = {
    "uint16": "H",
    "int16": "h",
    "uint32": "I",
    "int32": "i",
    "uint64": "Q",
    "int64": "q",
    "float16": "e",
    "float32": "f",
    "float64": "d",
}


# The largest finite number of each format, in its own bytes.
LARGEST = {
    "float16": b"\x7b\xff",
    "float32": b"\x7f\x7f\xff\xff",
    "float64": b"\x7f\xef" + b"\xff" * 6,
}
LOWER = ("minimum", "exclusiveMinimum")
UPPER = ("maximum", "exclusiveMaximum")


class Codec:
    """A property owns a span and masks within that span, not just its first cell."""

    def __init__(self, group: Any, member: Any, schema: dict) -> None:
        self.group, self.member, self.schema = group, member, schema
        self.name, self.table = member.property, group.table
        self.start = group.start + member.offset
        self.bits = member.physical_bits
        self.dtype = member.data_type
        self.span = member.bit_count if self.bits else member.width
        self.order = member.byte_order
        self.factor = (
            Fraction(str(member.multiplier))
            if member.multiplier is not None
            else Fraction(1)
        )
        self.shift = Fraction(str(member.value_offset or 0))
        self.validator = Draft7Validator(schema)
        if (
            self.dtype not in FORMATS
            and self.dtype != "bool"
            and not self.dtype.startswith("string")
        ):
            raise ValueError(f"{self.name}: unsupported codec {self.dtype}")

    def validate(self, value: Any) -> None:
        if not self.validator.is_valid(value):
            raise ValueError(
                f"{self.name}: value violates model constraints: {value!r}"
            )
        if type(value) is float and not math.isfinite(value):
            raise ValueError(f"{self.name}: non-finite value")

    def ordered(self, payload: bytes) -> bytes:
        # This involution matches the executable profile consumer semantics. Legacy
        # packed bit payloads ignore word order; packed strings ignore both.
        if self.bits and self.dtype.startswith("string"):
            return payload
        chunks = [payload[i : i + 2] for i in range(0, len(payload), 2)]
        if self.order.startswith("LE_"):
            chunks = [chunk[::-1] for chunk in chunks]
        if not self.bits and self.order.endswith("_LE"):
            chunks.reverse()
        return b"".join(chunks)

    def owned(self) -> dict[tuple[str, int], int]:
        """The mask of the bits that belong to the property, by table and address."""
        mask = 1 if self.bits else 0xFFFF
        if self.member.bit is not None:
            selected = self.ordered((1 << self.member.bit).to_bytes(2, "big"))
            mask = int.from_bytes(selected, "big")
        return {(self.table, self.start + i): mask for i in range(self.span)}

    def payload(self, cells: Any) -> bytes:
        values = [
            cells[self.table][i] for i in range(self.start, self.start + self.span)
        ]
        if self.bits:
            return bytes(
                sum(bool(bit) << (7 - j) for j, bit in enumerate(values[i : i + 8]))
                for i in range(0, len(values), 8)
            )
        return b"".join(int(value).to_bytes(2, "big") for value in values)

    def decode(self, cells: Any) -> Any:
        member = self.member
        if self.bits and self.dtype == "bool":
            values = [
                bool(cells[self.table][i])
                for i in range(self.start, self.start + self.span)
            ]
            return values[0] if member.scalar else values
        payload = self.payload(cells)
        if member.bit is not None:
            return bool(
                (int.from_bytes(self.ordered(payload), "big") >> member.bit) & 1
            )
        payload = self.ordered(payload)
        if self.dtype.startswith("string"):
            return payload[: int(self.dtype[6:])].decode("utf-8").rstrip("\0")
        raw = struct.unpack(">" + FORMATS[self.dtype], payload)[0]
        if member.scalar:
            return bool(raw)
        if self.dtype.startswith("float"):
            value = self.engineering(raw)
            if not math.isfinite(value):
                raise ValueError(f"{self.name}: non-finite decoded value")
            return value
        return self.engineering(raw)

    def engineering(self, raw: int | float) -> int | float:
        """The value of a raw value, a whole number as an int for integer wire types."""
        value = exact_value(raw, self.member.multiplier, self.member.value_offset)
        if isinstance(value, float):
            return value
        numerator, denominator = value.as_integer_ratio()
        return numerator if denominator == 1 else float(value)

    def raw_integer(self, value: int | float) -> int:
        """The raw integer that reads back as the value.

        Near the limit of a 64-bit type one double can stand for raw values on both
        sides of the limit; then the limit itself is served.
        """
        scaling = self.member.multiplier, self.member.value_offset
        raw: int = scaled_raw(value, *scaling)
        low, high = self.limits()
        limit = min(max(raw, low), high)
        if (
            limit != raw
            and self.member.value_offset is not None
            and isinstance(value, float)
            and scaled_value(limit, *scaling) == value
        ):
            return limit
        return raw

    def limits(self) -> tuple[int, int]:
        width = int(self.dtype.lstrip("uint"))
        if self.dtype.startswith("int"):
            return -(1 << (width - 1)), (1 << (width - 1)) - 1
        return 0, (1 << width) - 1

    def encode(self, value: Any) -> list[tuple[int, int]]:
        """Return (value, owned mask) for each wire cell, preserving other bits."""
        self.validate(value)
        member = self.member
        if self.bits and self.dtype == "bool":
            values = [value] if member.scalar else value
            if (
                not isinstance(values, list)
                or len(values) != self.span
                or any(type(v) is not bool for v in values)
            ):
                raise ValueError(f"{self.name}: expected {self.span} boolean bits")
            return [(int(v), 1) for v in values]
        length = self.span // 8 if self.bits else self.span * 2
        mask = b"\xff" * length
        if member.bit is not None:
            if type(value) is not bool:
                raise ValueError(f"{self.name}: expected boolean")
            mask = self.ordered((1 << member.bit).to_bytes(2, "big"))
            payload = mask if value else b"\0\0"
        elif self.dtype.startswith("string"):
            capacity = int(self.dtype[6:])
            payload = value.encode("utf-8")
            if len(payload) > capacity or value.endswith("\0"):
                raise ValueError(
                    f"{self.name}: string is not losslessly encodable in {capacity} bytes"
                )
            payload = self.ordered(payload.ljust(length, b"\0"))
        else:
            if member.scalar:
                if type(value) is not bool:
                    raise ValueError(f"{self.name}: expected boolean")
                raw: Any = int(value)
            else:
                if type(value) not in (int, float):
                    raise ValueError(f"{self.name}: expected a finite numeric value")
                try:
                    if self.dtype.startswith("float"):
                        raw = float(
                            exact_raw(value, member.multiplier, member.value_offset)
                            or 0
                        )
                    else:
                        # Exact decimals and the floats modpoll exports both map back.
                        raw = self.raw_integer(value)
                except DataError as exc:
                    raise ValueError(f"{self.name}: {exc}") from exc
            try:
                payload = self.ordered(struct.pack(">" + FORMATS[self.dtype], raw))
            except (OverflowError, struct.error) as exc:
                raise ValueError(
                    f"{self.name}: value cannot be encoded as {self.dtype}"
                ) from exc
        if self.bits:
            return [
                (int(bool(payload[i // 8] & (1 << (7 - i % 8)))), 1)
                for i in range(self.span)
            ]
        return [
            (
                int.from_bytes(payload[i : i + 2], "big"),
                int.from_bytes(mask[i : i + 2], "big"),
            )
            for i in range(0, length, 2)
        ]

    def initial(self, supplied: Any, explicit: bool) -> Any:
        if explicit:
            candidates = [supplied]
        elif "const" in self.schema:
            candidates = [self.schema["const"]]
        elif "default" in self.schema:
            candidates = [self.schema["default"]]
        elif "enum" in self.schema:
            candidates = list(self.schema["enum"])
        else:
            candidates = self.fallbacks()
        for value in candidates:
            try:
                encoded = self.encode(value)
                probe = {
                    self.table: {
                        self.start + i: raw for i, (raw, mask) in enumerate(encoded)
                    }
                }
                self.validate(self.decode(probe))
                return value
            except (ValueError, TypeError, UnicodeError):
                pass
        raise ValueError(
            f"{self.name}: no schema-valid encodable initial value; provide an explicit initial value"
        )

    def raw_grid(self) -> tuple[int, int, int] | None:
        """The lowest and highest raw integer that the schema allows, and their step.

        Exact rational interval arithmetic and a raw quantum avoid enumeration and float
        loss at 64-bit boundaries.
        """
        schema = self.schema
        low, high = self.limits()
        for key, lower, exclusive in [
            ("minimum", True, False),
            ("exclusiveMinimum", True, True),
            ("maximum", False, False),
            ("exclusiveMaximum", False, True),
        ]:
            if key not in schema:
                continue
            bound = (Fraction(str(schema[key])) - self.shift) / self.factor
            raw_lower = lower == (self.factor > 0)
            if raw_lower:
                low = max(low, math.floor(bound) + 1 if exclusive else math.ceil(bound))
            else:
                high = min(
                    high, math.ceil(bound) - 1 if exclusive else math.floor(bound)
                )
        quantum, first = 1, 0
        whole = 1 if schema.get("type") == "integer" else None
        if multiple := schema.get("multipleOf", whole):
            # Solve raw × ratio + shift ≡ 0 modulo the step, in units of the step.
            step = Fraction(str(multiple))
            ratio, shift = self.factor / step, self.shift / step
            quantum = ratio.denominator
            needed = -shift * quantum
            if needed.denominator != 1:
                return None
            first = needed.numerator * pow(ratio.numerator, -1, quantum) % quantum
        lowest = math.ceil(Fraction(low - first, quantum)) * quantum + first
        highest = math.floor(Fraction(high - first, quantum)) * quantum + first
        return (lowest, highest, quantum) if lowest <= highest else None

    def numeric(self) -> bool:
        """Whether the point holds numbers, more than one of them."""
        return (
            self.dtype in FORMATS
            and self.member.bit is None
            and not self.member.scalar
            and self.schema.get("type") in ("integer", "number")
            and bool(self.factor)
        )

    @cached_property
    def range(self) -> tuple[float, float]:
        """The lowest and highest value of a numeric point."""
        if not self.dtype.startswith("float"):
            grid = self.raw_grid()
            ends = [float(self.engineering(raw)) for raw in grid[:2]] if grid else [0]
            return min(ends), max(ends)
        largest = struct.unpack(">" + FORMATS[self.dtype], LARGEST[self.dtype])[0]
        ends = sorted(self.engineering(raw) for raw in (-largest, largest))
        schema = self.schema
        return (
            max(ends[0], *(schema.get(k, ends[0]) for k in LOWER)),
            min(ends[1], *(schema.get(k, ends[1]) for k in UPPER)),
        )

    def nearest(self, value: float) -> int | float | None:
        """The value of a numeric point that is closest to this one, if it has any."""
        if not self.numeric():
            return None
        low, high = self.range
        value = min(max(value, low), high)
        if self.dtype.startswith("float"):
            found = self.nearest_float(value)
            if found is None:
                # A limit can be excluded, or lie between two numbers of the format.
                inside = min(max(abs(value), 1) / 1000, (high - low) / 2)
                found = self.nearest_float(
                    value + (inside if value <= low else -inside)
                )
            return found
        grid = self.raw_grid()
        if grid is None:
            return None
        lowest, highest, quantum = grid
        exact = (Fraction(value) - self.shift) / self.factor
        steps = round((exact - lowest) / quantum)
        raw = min(max(lowest + steps * quantum, lowest), highest)
        return self.accepted(self.engineering(raw))

    def nearest_float(self, value: float) -> int | float | None:
        whole = 1 if self.schema.get("type") == "integer" else None
        if step := self.schema.get("multipleOf", whole):
            value = float(round(Fraction(value) / Fraction(str(step))) * step)
        raw = (value - float(self.shift)) / float(self.factor)
        form = ">" + FORMATS[self.dtype]
        return self.accepted(
            self.engineering(struct.unpack(form, struct.pack(form, raw))[0])
        )

    def accepted(self, value: int | float) -> int | float | None:
        try:
            self.encode(value)
        except ValueError:
            return None
        return value

    def fallbacks(self) -> list:
        schema = self.schema
        if schema.get("type") == "boolean":
            return [False, True]
        if schema.get("type") == "array":
            item = schema.get("items", {})
            preferred = next(
                (v for v in [False, True] if Draft7Validator(item).is_valid(v)), False
            )
            return [[preferred] * self.span]
        if self.dtype.startswith("string"):
            length = schema.get("minLength", 0)
            capacity = int(self.dtype[6:])
            return ["", "x" * length] if length <= capacity else [""]
        if not self.factor:
            return [self.engineering(0)]
        candidates: list = [0]
        if self.dtype.startswith(("int", "uint")):
            grid = self.raw_grid()
            if grid is None:
                return candidates
            candidates.extend(self.engineering(raw) for raw in grid[:2])
            return candidates
        for key in ("minimum", "exclusiveMinimum", "maximum", "exclusiveMaximum"):
            if key in schema:
                bound = schema[key]
                candidates.append(bound)
                float_raw = float((Fraction(str(bound)) - self.shift) / self.factor)
                try:
                    packed = struct.pack(">" + FORMATS[self.dtype], float_raw)
                    number = int.from_bytes(packed, "big")
                    neighbors = [number - 1, number + 1]
                    if float_raw == 0:
                        neighbors.extend([1, (1 << (8 * len(packed) - 1)) | 1])
                    for neighbor in neighbors:
                        if 0 <= neighbor < 1 << (8 * len(packed)):
                            adjusted = self.engineering(
                                struct.unpack(
                                    ">" + FORMATS[self.dtype],
                                    neighbor.to_bytes(len(packed), "big"),
                                )[0]
                            )
                            if math.isfinite(adjusted):
                                candidates.append(adjusted)
                except (OverflowError, struct.error):
                    pass
        if "multipleOf" in schema:
            step = Fraction(str(schema["multipleOf"]))
            candidates.extend([float(step), -float(step)])
            for key in ("minimum", "exclusiveMinimum", "maximum", "exclusiveMaximum"):
                if key not in schema:
                    continue
                ratio = Fraction(str(schema[key])) / step
                if key in ("minimum", "exclusiveMinimum"):
                    number = (
                        math.floor(ratio) + 1
                        if key == "exclusiveMinimum"
                        else math.ceil(ratio)
                    )
                else:
                    number = (
                        math.ceil(ratio) - 1
                        if key == "exclusiveMaximum"
                        else math.floor(ratio)
                    )
                candidates.append(float(number * step))
        return candidates
