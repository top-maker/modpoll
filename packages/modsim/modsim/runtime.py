"""Independent device state, local behavior hooks and atomic protocol access."""

import asyncio
import importlib.util
import inspect
import logging
import math
import random
from collections.abc import Iterable
from typing import AbstractSet, Any

from pymodbus.constants import ExcCodes

from .wot import FUNCTIONS
from .codec import Codec
from .faults import Faults
from .readings import Readings

_LOG = logging.getLogger(__name__)

# The cells of one property, or of several: (table, address) to (raw bits, owned mask).
Layer = dict[tuple[str, int], tuple[int, int]]


def merge(layers: dict[str, Layer], *, exact: bool = False) -> Layer:
    """Combine cells; a later property wins, or with ``exact`` a contradiction is an error."""
    merged: Layer = {}
    for name, layer in layers.items():
        for key, (raw, mask) in layer.items():
            previous, owned = merged.get(key, (0, 0))
            if exact and (previous ^ raw) & owned & mask:
                raise ValueError(f"{name}: conflicting alias values")
            merged[key] = ((previous & ~mask) | (raw & mask), owned | mask)
    return merged


class Device:
    """Property API for executable profile wire mappings.

    Internal updates can change read-only measurements; Modbus writes cannot.
    Hooks are synchronous and must not block. Each instance has its own module.

    ``cells`` holds what generators, bindings, scripts and clients wrote. Values set
    from outside lie over it (``forced``): clients read them, the simulation does not.
    """

    def __init__(self, model: Any, cells: Any, schemas: Any, access: Any) -> None:
        self.unit_id = model.unit_id
        self.name = model.title
        self.cells = cells
        self.access = access
        self.schemas = schemas
        self.members = {
            member.property: (group, member)
            for group in model.groups
            for member in group.members
        }
        self.codecs = {
            name: Codec(group, member, schemas[name])
            for name, (group, member) in self.members.items()
        }
        self.write_masks: dict[str, dict[int, int]] = {}
        self.random = random.Random(0)
        self.parameters: dict[str, Any] = {}
        self.script: Any = None
        self.tick_interval = 1.0
        self.generators: dict[str, Any] = {}
        self.bindings: dict[str, str] = {}
        self.write_policy = "hold"
        self.held: set[str] = set()
        # Points that a script has set: their values are the script's from then on.
        self.scripted: set[str] = set()
        self.in_script = False
        self.readings: Readings | None = None
        self.elapsed = 0.0
        self.forced: dict[str, Layer] = {}
        self.overlay: Layer = {}
        self.faults = Faults()
        # Previous raw values of cells changed by the write in progress, so a
        # rejected write restores only what it touched.
        self.journal: dict[tuple[str, int], Any] | None = None

    def get(self, name: str) -> Any:
        """Read the current property value, including previous client writes."""
        return self.codecs[name].decode(self.cells)

    def set(self, name: str, value: Any) -> None:
        """Update a measurement or output by property name."""
        self.set_many({name: value})

    def affected(self, touched: AbstractSet[tuple[str, int]]) -> list[str]:
        return [
            name
            for name, codec in self.codecs.items()
            if any(
                (codec.table, i) in touched
                for i in range(codec.start, codec.start + codec.span)
            )
        ]

    def validate_cells(self, touched: AbstractSet[tuple[str, int]]) -> dict[str, Any]:
        changes = {}
        for name in self.affected(touched):
            value = self.get(name)
            self.codecs[name].validate(value)
            changes[name] = value
        return changes

    def encode(self, values: dict[str, Any]) -> dict[str, Layer]:
        layers = {}
        for name, value in values.items():
            if name not in self.codecs:
                raise ValueError(f"{self.name}: unknown property {name}")
            codec = self.codecs[name]
            layers[name] = {
                (codec.table, codec.start + offset): cell
                for offset, cell in enumerate(codec.encode(value))
            }
        return layers

    def set_many(self, values: dict[str, Any], *, initializing: bool = False) -> None:
        """Validate spans and aliases before atomically committing raw cells."""
        if self.in_script:
            self.scripted.update(values)
        updates = merge(self.encode(values), exact=True)
        old = {
            (table, address): self.cells[table][address] for table, address in updates
        }
        if self.journal is not None:
            for key, raw in old.items():
                self.journal.setdefault(key, raw)
        try:
            for (table, address), (raw, mask) in updates.items():
                value = (int(self.cells[table][address]) & ~mask) | (raw & mask)
                self.cells[table][address] = (
                    bool(value) if table in ("coil", "discrete_input") else value
                )
            if initializing:
                for name in values:
                    self.codecs[name].validate(self.get(name))
            else:
                self.validate_cells(set(updates))
        except Exception:
            for (table, address), raw in old.items():
                self.cells[table][address] = raw
            raise

    def visible_cell(self, table: str, address: int) -> int | bool:
        """The raw value a client reads."""
        raw: int | bool = self.cells[table][address]
        if (table, address) not in self.overlay:
            return raw
        forced, mask = self.overlay[table, address]
        value = (int(raw) & ~mask) | forced
        return bool(value) if table in ("coil", "discrete_input") else value

    def visible(self, name: str) -> Any:
        """The property value a client reads."""
        codec = self.codecs[name]
        addresses = range(codec.start, codec.start + codec.span)
        return codec.decode(
            {codec.table: {i: self.visible_cell(codec.table, i) for i in addresses}}
        )

    def cover(self, forced: dict[str, Layer]) -> None:
        self.forced, self.overlay = forced, merge(forced)

    def force(self, values: dict[str, Any]) -> None:
        """Show clients these values, all or none, until released or written by a client."""
        layers = self.encode(values)
        touched = merge(layers, exact=True).keys()
        previous = self.forced
        kept = {name: layer for name, layer in previous.items() if name not in values}
        self.cover(kept | layers)
        try:
            for name in self.affected(touched):
                self.codecs[name].validate(self.visible(name))
        except Exception:
            self.cover(previous)
            raise

    def release(self, names: Iterable[str]) -> None:
        """Let properties follow their generator, binding, script or reading tag again."""
        released = set(names)
        held = self.held & released
        self.held -= held
        try:
            if held:
                self.set_many(self.generated(held))
                self.apply_bindings()
                self.derive(0.0)
        except Exception:
            self.held |= held
            raise
        self.cover({n: layer for n, layer in self.forced.items() if n not in released})

    def hook(self, name: str, *args: Any) -> None:
        callback = getattr(self.script, name, None)
        if callback:
            self.in_script = True
            try:
                result = callback(self, *args)
            finally:
                self.in_script = False
            if inspect.isawaitable(result):
                if inspect.iscoroutine(result):
                    result.close()
                raise ValueError(f"{name}: script hooks must be synchronous")

    def load_script(self, path: str, source: bytes | None = None) -> None:
        spec = importlib.util.spec_from_file_location(
            f"modsim_behavior_{self.unit_id}", path
        )
        if spec is None or spec.loader is None:
            raise ValueError(f"cannot load script: {path}")
        self.script = importlib.util.module_from_spec(spec)
        if source is None:
            spec.loader.exec_module(self.script)
        else:
            exec(compile(source, path, "exec"), self.script.__dict__)
        for name in ("initialize", "tick", "on_write"):
            callback = getattr(self.script, name, None)
            if callback is not None and (
                not callable(callback) or inspect.iscoroutinefunction(callback)
            ):
                raise ValueError(f"{path}: {name} must be a synchronous function")

    def advance(self, elapsed: float, dt: float) -> None:
        self.elapsed = elapsed
        held = self.held if self.write_policy == "hold" else set()
        self.set_many(self.generated(self.generators.keys() - held))
        self.hook("tick", elapsed, dt)
        self.apply_bindings()
        self.derive(dt)

    def derive(self, dt: float) -> None:
        """Bring the points calculated from other readings up to date, then their copies."""
        if self.readings is not None:
            self.readings.update(dt)
            self.apply_bindings()

    def generated(self, names: AbstractSet[str]) -> dict[str, Any]:
        """The current values of the generators among these properties."""
        elapsed = self.elapsed
        values = {}
        for name, rule in self.generators.items():
            if name not in names:
                continue
            kind = rule["kind"]
            if kind == "constant":
                value = rule["value"]
            elif kind == "sine":
                value = rule["center"] + rule["amplitude"] * math.sin(
                    2 * math.pi * elapsed / rule["period"]
                )
            elif kind == "ramp":
                value = rule["start"] + rule["rate"] * elapsed
                value = min(rule["maximum"], max(rule["minimum"], value))
            elif kind == "noise":
                value = (
                    self.random.randint(
                        math.ceil(rule["minimum"]), math.floor(rule["maximum"])
                    )
                    if self.schemas[name].get("type") == "integer"
                    else self.random.uniform(rule["minimum"], rule["maximum"])
                )
            else:
                raise ValueError(f"unknown generator: {kind}")
            if self.schemas[name].get("type") == "integer" and type(value) is not bool:
                value = round(value)
            values[name] = value
        return values

    def apply_bindings(self) -> None:
        """Copy sources to targets; under hold a client-written target stays put."""
        hold = self.write_policy == "hold"
        self.set_many(
            {
                target: self.get(source)
                for target, source in self.bindings.items()
                if not (hold and target in self.held)
            }
        )

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        start = previous = loop.time()
        while True:
            await asyncio.sleep(self.tick_interval)
            now = loop.time()
            try:
                self.advance(now - start, now - previous)
            except Exception:
                _LOG.exception(
                    "Simulation failed for %s (Unit ID %s)", self.name, self.unit_id
                )
                raise
            previous = now


class RuntimeContext:
    """Exact-address protocol boundary, isolated by Unit ID."""

    def __init__(self, devices: list[Device]) -> None:
        self.devices = {device.unit_id: device for device in devices}

    def device_ids(self) -> list[int]:
        return list(self.devices)

    async def async_getValues(
        self, device_id: int, func_code: int, address: int, count: int = 1
    ) -> Any:
        device = self.devices.get(device_id)
        if device is None:
            return ExcCodes.GATEWAY_NO_RESPONSE
        # PyModbus uses FC5/6 getValues internally to build the write echo;
        # these are not protocol read operations and must support writeOnly.
        if error := device.access(func_code, address, count, func_code in (5, 6)):
            return error
        table = FUNCTIONS[func_code]
        return [
            device.visible_cell(table, item) for item in range(address, address + count)
        ]

    async def async_setValues(
        self,
        device_id: int,
        func_code: int,
        address: int,
        values: list[int] | list[bool],
    ) -> Any:
        device = self.devices.get(device_id)
        if device is None:
            return ExcCodes.GATEWAY_NO_RESPONSE
        if error := device.access(func_code, address, len(values), True):
            return error
        table = FUNCTIONS[func_code]
        journal: dict[tuple[str, int], Any] = {}
        device.journal = journal
        held, scripted = device.held.copy(), device.scripted.copy()
        try:
            touched = {(table, item) for item in range(address, address + len(values))}
            written = [
                name
                for name in device.affected(touched)
                if device.codecs[name].member.writable
            ]
            # A client may write only some registers of a forced value; the others keep it.
            for name in written:
                for key, (_, mask) in device.forced.get(name, {}).items():
                    raw = device.cells[key[0]][key[1]]
                    shown = device.visible_cell(*key)
                    journal.setdefault(key, raw)
                    device.cells[key[0]][key[1]] = type(raw)(
                        (int(raw) & ~mask) | (int(shown) & mask)
                    )
            full_mask = 1 if table in ("coil", "discrete_input") else 65535
            for offset, value in enumerate(values):
                current_address = address + offset
                allowed = device.write_masks[table].get(current_address, 0)
                current = int(device.visible_cell(table, current_address))
                if (current ^ int(value)) & (full_mask ^ allowed):
                    raise ValueError("write changes read-only or unconfigured bits")
                raw = device.cells[table][current_address]
                journal.setdefault((table, current_address), raw)
                device.cells[table][current_address] = type(raw)(
                    (int(raw) & ~allowed) | (int(value) & allowed)
                )
            changes = device.validate_cells(touched)
            # Read-only aliases are re-decoded but not written, so their generators keep running.
            device.held.update(written)
            device.hook("on_write", changes)
            device.apply_bindings()
            device.cover(
                {n: layer for n, layer in device.forced.items() if n not in written}
            )
        except Exception:
            for (name, address), raw in journal.items():
                device.cells[name][address] = raw
            device.held, device.scripted = held, scripted
            _LOG.exception("Write rejected by device %s", device.name)
            return ExcCodes.ILLEGAL_VALUE
        finally:
            device.journal = None
        return None
