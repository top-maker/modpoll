"""Values of points with a reading tag: typical measurements that agree with each other."""

from collections.abc import Iterable
from contextlib import suppress
from dataclasses import dataclass
from itertools import product
import math
import re
from typing import TYPE_CHECKING, Any

from .codec import Codec

if TYPE_CHECKING:
    from .runtime import Device

TAG = "modpoll:reading/"
PHASES = (1, 2, 3)
LINES = {(1, 2): "voltage/l1-l2", (2, 3): "voltage/l2-l3", (3, 1): "voltage/l3-l1"}
POWERS = ("active-power", "reactive-power", "apparent-power", "power-factor")
KNOWN = re.compile(
    r"voltage/(l[123]-(n|unstated)|l1-l2|l2-l3|l3-l1)|current/l[123]|frequency"
    r"|((re)?active-power|apparent-power|power-factor)/(total|l[123])"
    r"|(re)?active-energy/((import|export)/(total|tariff-\d+)|(sum|unstated)/total)"
    r"|(analog|digital)-(input|output)/channel-\d+"
)

# Typical measurements in V, A, Hz and Wh or varh. The phases differ, so that a client
# that mixes them up is noticed. The first level that fits the points is used.
SPREAD = {1: 1.0, 2: 0.997, 3: 1.003}
VOLTAGES = (230.0, 120.0, 60.0, 24.0, 6350.0)
CURRENTS = {1: 5.0, 2: 4.6, 3: 5.3}
LOADS = (1.0, 0.5, 0.2, 0.1, 0.05, 0.02, 0.01, 10.0, 100.0, 1000.0)
POWER_FACTORS = {1: 0.95, 2: 0.94, 3: 0.96}
POWER_FACTOR = 0.95
FREQUENCY = 50.0
COUNTERS = {
    ("active-energy", "import"): 12_345_678.0,
    ("active-energy", "export"): 123_456.0,
    ("reactive-energy", "import"): 4_057_000.0,
    ("reactive-energy", "export"): 45_600.0,
}


def _units(*symbols: str, prefixes: str = " kM") -> dict[str | None, float]:
    factors = {"m": 1e-3, " ": 1.0, "k": 1e3, "M": 1e6, "G": 1e9}
    return {(p + s).strip(): factors[p] for s in symbols for p in prefixes}


# The factor from each known unit of a reading to its base unit.
UNITS: dict[str, dict[str | None, float]] = {
    "voltage": _units("V", prefixes="m k"),
    "current": _units("A", prefixes="m k"),
    "frequency": {"Hz": 1.0},
    "active-power": _units("W"),
    "reactive-power": _units("var", "VAR", "VAr", "Var"),
    "apparent-power": _units("VA"),
    "power-factor": {None: 1.0, "": 1.0, "1": 1.0, "%": 0.01},
    "active-energy": _units("Wh", prefixes=" kMG"),
    "reactive-energy": _units("varh", "VARh", "VArh", "Varh", prefixes=" kMG"),
}
# The usual span of an analog channel in each known unit.
SPANS: dict[str | None, tuple[float, float]] = {
    "mV": (10.0, 90.0),
    "V": (1.0, 9.0),
    "mA": (4.0, 20.0),
    "°C": (15.0, 45.0),
    "Ω": (100.0, 120.0),
    "\N{OHM SIGN}": (100.0, 120.0),
    "%": (10.0, 90.0),
    "count": (1000.0, 30000.0),
}


@dataclass(frozen=True)
class Point:
    name: str
    codec: Codec
    factor: float


class Readings:
    """Gives the tagged points of a device their values and keeps them in agreement.

    A point is *fixed* when something else gives its value; that value is then an input.
    """

    def __init__(self, device: "Device", given: Iterable[str]) -> None:
        self.device = device
        self.points: dict[str, Point] = {}
        self.channels: dict[str, dict[int, str]] = {}
        self.unknown: list[str] = []
        self.fixed = set(given)
        self.counted = dict.fromkeys(COUNTERS, 0.0)
        self.scale = 1.0
        owned: dict[tuple[str, int], int] = {}
        for name in self.fixed:
            self._own(owned, device.codecs[name].owned())
        for name, schema in device.schemas.items():
            reading = _reading(schema)
            if reading is None or not device.codecs[name].member.readable:
                continue
            bits = device.codecs[name].owned()
            if any(mask & owned.get(key, 0) for key, mask in bits.items()):
                self.fixed.add(name)  # Another point already decides these bits.
            else:
                self._own(owned, bits)
            self._add(name, reading, schema)

    @staticmethod
    def _own(
        owned: dict[tuple[str, int], int], bits: dict[tuple[str, int], int]
    ) -> None:
        for key, mask in bits.items():
            owned[key] = owned.get(key, 0) | mask

    def _add(self, name: str, reading: str, schema: dict) -> None:
        kind, unit = reading.split("/")[0], schema.get("unit")
        codec = self.device.codecs[name]
        boolean = schema.get("type") == "boolean"
        reason = None
        if not KNOWN.fullmatch(reading):
            reason = "unknown reading"
        elif kind.startswith("digital"):
            if not boolean and codec.nearest(1) is None:
                reason = "no single state"
        elif unit not in (SPANS if kind.startswith("analog") else UNITS[kind]):
            reason = f"unit {unit}" if unit else "no unit"
        elif codec.nearest(0) is None:
            reason = "no fitting number"
        if reason:
            if name not in self.fixed:
                self.unknown.append(f"{name} ({reason})")
        elif kind in UNITS:
            self.points[reading] = Point(name, codec, UNITS[kind][unit])
        else:
            self.channels.setdefault(kind, {})[int(reading.rsplit("-", 1)[1])] = name

    def start(self) -> list[str]:
        """Set each point that nothing else gives a value, and return their names."""
        done = [
            name
            for kind, channels in self.channels.items()
            for name in self._start_channels(kind, channels)
        ]
        self.scale = self._counter_scale()
        while True:
            chosen = self._typical()
            refused = [n for n, value in chosen.items() if not self._set(n, value)]
            if not refused:
                return done + list(chosen)
            self._drop(refused)

    def update(self, dt: float) -> None:
        """Calculate the derived points again from the present measurements."""
        device = self.device
        fixed = self.fixed | device.scripted
        if device.write_policy == "hold":
            fixed |= device.held
        sheet = self._sheet(fixed)
        sheet.derive(self.counted, self.scale, dt)
        try:
            device.set_many(sheet.chosen)
        except ValueError:
            # Another point on the same registers refuses one of the values.
            for name, value in sheet.chosen.items():
                self._set(name, value)

    def _sheet(self, fixed: set[str]) -> "Sheet":
        values = {
            reading: self.device.get(point.name) * point.factor
            for reading, point in self.points.items()
        }
        own = {r for r, point in self.points.items() if point.name not in fixed}
        return Sheet(self.points, values, own)

    def _set(self, name: str, value: Any) -> bool:
        with suppress(ValueError):
            self.device.set(name, value)
            return True
        return False

    def _drop(self, names: list[str]) -> None:
        self.unknown += [f"{name} (overlapping point)" for name in names]
        self.points = {r: p for r, p in self.points.items() if p.name not in names}

    def _typical(self) -> dict[str, Any]:
        """The values at the first level that every point can hold, or the best one."""
        best: Sheet | None = None
        for volts, load in product(VOLTAGES, LOADS):
            sheet = self._sheet(self.fixed)
            sheet.measure(volts, load)
            sheet.derive(self.counted, self.scale, 0.0)
            if best is None or sheet.misfits < best.misfits:
                best = sheet
            if not best.misfits:
                break
        assert best is not None
        return best.chosen

    def _counter_scale(self) -> float:
        """The start of the counters, small enough to leave each at least half its range."""
        limits = [
            point.codec.range[1] * point.factor
            for reading, point in self.points.items()
            if "-energy/" in reading and point.name not in self.fixed
        ]
        scale, start = 1.0, max(COUNTERS.values()) * 2.1
        while limits and scale > 1e-9 and start * scale > min(limits):
            scale /= 10
        return scale

    def _start_channels(self, kind: str, channels: dict[int, str]) -> list[str]:
        done = []
        used: set[Any] = set()
        for position, number in enumerate(sorted(channels)):
            name = channels[number]
            if name in self.fixed:
                continue
            codec = self.device.codecs[name]
            if kind.startswith("digital"):
                state = position % 2 == 0
                boolean = codec.schema.get("type") == "boolean"
                value = state if boolean else codec.nearest(int(state))
            else:
                value = _channel_value(codec, position, len(channels), used)
                used.add(value)
            if self._set(name, value):
                done.append(name)
            else:
                self.unknown.append(f"{name} (overlapping point)")
        return done


class Sheet:
    """One set of measurements in base units, each as its point shows it."""

    def __init__(
        self, points: dict[str, Point], values: dict[str, float], own: set[str]
    ) -> None:
        self.points, self.values, self.own = points, values, own
        self.chosen: dict[str, Any] = {}
        self.misfits = 0

    def put(self, reading: str, wanted: float, *, typical: bool = False) -> None:
        """Choose the nearest value that the point can hold, unless its value is fixed."""
        if reading not in self.own:
            return
        point = self.points[reading]
        target = wanted / point.factor
        value = point.codec.nearest(target)
        if value is None:
            self.misfits += 1
            return
        self.chosen[point.name] = value
        shown = self.values[reading] = value * point.factor
        low, high = point.codec.range
        if not low <= target <= high or (
            typical and abs(shown - wanted) > 0.1 * abs(wanted)
        ):
            self.misfits += 1

    def fixed(self, reading: str) -> bool:
        return reading in self.points and reading not in self.own

    def measure(self, volts: float, load: float) -> None:
        """Choose the measurements that others are calculated from."""
        self.put("frequency", FREQUENCY, typical=True)
        self.put("power-factor/total", POWER_FACTOR, typical=True)
        for n in PHASES:
            self.put(f"voltage/l{n}-n", volts * SPREAD[n], typical=True)
            self.put(f"voltage/l{n}-unstated", volts * SPREAD[n], typical=True)
            self.put(f"current/l{n}", CURRENTS[n] * load, typical=True)
            self.put(f"power-factor/l{n}", POWER_FACTORS[n], typical=True)
        for (a, b), reading in LINES.items():
            line = _line(volts * SPREAD[a], volts * SPREAD[b])
            self.put(reading, line, typical=True)

    def phase_voltages(self) -> dict[int, float]:
        found = {
            n: self.values[reading]
            for n in PHASES
            for reading in (f"voltage/l{n}-unstated", f"voltage/l{n}-n")
            if reading in self.points
        }
        lines = [self.values[r] for r in LINES.values() if r in self.points]
        if found:
            other = sum(found.values()) / len(found)
        elif lines:
            other = sum(lines) / len(lines) / math.sqrt(3)
        else:
            other = VOLTAGES[0]
        return {n: found.get(n, other) for n in PHASES}

    def phases(self, voltages: Iterable[int]) -> list[int]:
        """The measured phases: those with a current or power, else those with a voltage."""
        kinds = ("current", *POWERS)
        found = [n for n in PHASES if any(f"{k}/l{n}" in self.points for k in kinds)]
        return found or list(voltages) or list(PHASES)

    def derive(
        self, counted: dict[tuple[str, str], float], scale: float, dt: float
    ) -> None:
        """Calculate line voltages, powers and energies from the measurements."""
        volts = self.phase_voltages()
        measured = [
            n
            for n in PHASES
            if self.points.keys() & {f"voltage/l{n}-n", f"voltage/l{n}-unstated"}
        ]
        if measured:
            for (a, b), reading in LINES.items():
                self.put(reading, _line(volts[a], volts[b]))
        total = "power-factor/total"
        sums = dict.fromkeys(POWERS[:3], 0.0)
        phases = self.phases(measured)
        for n in phases:
            if self.fixed(total):
                self.put(f"power-factor/l{n}", self.values[total])
            factor = self.values.get(
                f"power-factor/l{n}", self.values.get(total, POWER_FACTOR)
            )
            factor = max(-1.0, min(1.0, factor))
            apparent = volts[n] * self.values.get(f"current/l{n}", CURRENTS[n])
            parts = (factor, math.sqrt(1 - factor * factor), 1.0)
            for kind, part in zip(POWERS, parts):
                reading = f"{kind}/l{n}"
                self.put(reading, apparent * part)
                fixed = self.fixed(reading)
                sums[kind] += self.values[reading] if fixed else apparent * part
        if sums["apparent-power"] and any(
            f"power-factor/l{n}" in self.points for n in phases
        ):
            self.put(total, sums["active-power"] / sums["apparent-power"])
        for kind, value in sums.items():
            reading = f"{kind}/total"
            self.put(reading, value)
            if self.fixed(reading):
                sums[kind] = self.values[reading]
        for kind in ("active", "reactive"):
            energy = sums[f"{kind}-power"] * dt / 3600
            both = 0.0
            for direction, added in (("import", energy), ("export", -energy)):
                key = f"{kind}-energy", direction
                counted[key] += max(added, 0.0)
                both += self.count(
                    f"{key[0]}/{direction}", COUNTERS[key] * scale, counted[key]
                )
            for name in ("sum", "unstated"):
                self.put(f"{kind}-energy/{name}/total", both)

    def count(self, counter: str, start: float, counted: float) -> float:
        """Choose one energy counter and its tariffs; returns what the total shows."""
        total = f"{counter}/total"
        tariffs = sorted(
            (r for r in self.points if r.startswith(f"{counter}/tariff-")),
            key=lambda r: int(r.rsplit("-", 1)[1]),
        )
        own = [reading for reading in tariffs if reading in self.own]
        if self.fixed(total):
            left = self.values[total] - sum(
                self.values[r] for r in tariffs if r not in self.own
            )
            for position, reading in enumerate(own, 1):
                share = left if position == len(own) else left * 0.6
                self.put(reading, max(share, 0.0))
                left -= self.values[reading]
            return self.values[total]
        # The first tariff is the active one and counts.
        left = start
        for position, reading in enumerate(tariffs, 1):
            share = left if position == len(tariffs) else left * 0.6
            left -= share
            self.put(reading, share + (counted if reading in own[:1] else 0.0))
        value = sum(self.values[r] for r in tariffs) if tariffs else start + counted
        self.put(total, value)
        return value


def _reading(schema: dict) -> str | None:
    types = schema.get("@type", [])
    for value in types if isinstance(types, list) else [types]:
        if isinstance(value, str) and value.startswith(TAG):
            return value.removeprefix(TAG)
    return None


def _line(a: float, b: float) -> float:
    """The voltage between two phases that are a third of a period apart."""
    return math.sqrt(a * a + b * b + a * b)


def _channel_value(codec: Codec, position: int, count: int, used: set[Any]) -> Any:
    """A value inside the declared range that no earlier channel has, if there is one."""
    lowest, highest = codec.range
    usual = SPANS[codec.schema.get("unit")]
    span = usual[1] - usual[0]
    low, high = max(lowest, usual[0]), min(highest, usual[1])
    if high - low < span / 2:
        # The declared range misses the usual span: stay near its closer end.
        above = lowest > usual[0]
        low = lowest if above else max(lowest, highest - span)
        high = min(highest, lowest + span) if above else highest
    value = None
    for attempt in range(count):
        step = (position + attempt) % count + 1
        value = codec.nearest(low + (high - low) * step / (count + 1))
        if value not in used:
            break
    return value
