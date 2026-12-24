# Model-driven simulation

modsim depends on an exact published modpoll-wot version. Model parsing and TM instantiation belong to that
shared package; Modsim owns state and protocol execution.

## One device

```bash
uv run modsim --config examples/models/products/advantech/adam-5017uh/model.tm.json \
  --unit-id 1 --port 5020 \
  --data examples/models/products/advantech/adam-5017uh/model.sim.json
```

Without `--port`, the listener uses 5020; port 502 needs administrator rights on
Linux and on macOS for `127.0.0.1`; modsim then explains how to rerun with sudo
or choose a port above 1023.

`--config` also accepts HTTPS model URLs. GitHub `blob` links are converted to
raw file URLs. Prefer a tag or commit SHA for repeatable runs; branch URLs change.
Downloads have a 15-second timeout and a 1 MiB limit, and use the shared bounded
JSON loader. Only models are downloaded; no script is fetched or executed from a
model. JSON-LD context URLs are vocabulary identifiers, not execution sources.

The configured runtime supports profile 1.0 integer types (16/32/64-bit,
signed/unsigned), IEEE float16/32/64, fixed-capacity UTF-8 strings, register and
physical scalar booleans, physical boolean arrays, register bit selectors and explicit legacy-MSB packed bit payloads.
Byte and word ordering follow the shared contract; legacy packed bit numeric
payloads ignore word ordering, and packed strings ignore both, matching Modpoll.

Initialization, script updates, generators and Modbus writes use the same codec.
Integer-wire multipliers are inverted with exact rational arithmetic: values that
require fractional raw integers or overflow are rejected instead of truncated.
Negative factors are supported. A zero factor can only encode engineering zero,
using raw zero. IEEE values use their representable wire precision; startup
reports and `device.get` return the decoded value. Model constraints apply after
quantization too: an unrepresentable exact `const` is rejected. Numeric initial
values use bounded candidates and arithmetic, not enumeration of 32/64-bit ranges.
Complex constraints may require an explicit initial value/default/enum.

Strings must fit their UTF-8 byte capacity, use zero padding and cannot end in
NUL (consumers strip trailing NULs). Physical bit arrays have their declared
length. No engineering-unit conversion is guessed for raw ADAM
channels. Profile 1.0 is required; the unconfigured demonstration is unchanged.

## Typical values

A point with a [reading tag](../modpoll-wot/profile.md#reading-tags) has a believable value without a data file. The
first of these that gives a value for a point is used:

1. `--initial`
2. simulation data
3. the model: `const`, `default` or the first `enum` value
4. the reading tag
5. zero, or the nearest value that the point allows

A value that you set through the [control interface](control-interface.md) or that a client writes replaces the present one.

| Reading | Value |
| --- | --- |
| Voltage, current, power factor, frequency | About 230 V between phase and neutral, 5 A, 0.95 and 50 Hz, or a smaller or larger level when the points cannot hold these; the phases differ a little |
| Line-to-line voltage | Calculated from the phase voltages; about 400 V when the model has none |
| Active, reactive and apparent power | Calculated from voltage, current and power factor, per phase and in total |
| Active and reactive energy | Rises with the power, export instead of import when the power is negative; a total is the sum of its tariffs, and tariff 1 counts |
| Analog inputs and outputs | A different value for each channel, inside `minimum` and `maximum` |
| Digital inputs and outputs | On and off in turn, starting with on |

- Units such as W, kW and MW are converted. Each value is the nearest one that its point can show.
- Calculated values follow voltages, currents and power factors from your data, generators or scripts, once per `tick`.
- A value that you give stays as it is, even if it contradicts the others. To choose the power, give the current instead.
- Without a power factor in the model, 0.95 is used. A current without a voltage point uses the average of the other
  phases, or 230 V.
- A counter that reaches the highest value of its point stays there.
- When modsim does not know a tag or its unit, the point stays as it is without a tag, and the start log names it.

## Managed deployments

For repeatable startup and runtime updates, use deployment version 2 and
`modsim up`. See [managed deployments](managed-deployments.md) for the YAML
contract, TM parameters, dynamic device lifecycle and TD export.
The ADAM lab example starts two independent devices on one listener:

```bash
uv run modsim up -f examples/deployment.yaml
```

Paths in deployment files, including data and script paths, are relative to the
deployment directory. Unit IDs and TD identities must
be unique. Unknown addresses or Unit IDs never inherit another device's state.

## Simulation data

`--data` takes a local path or HTTPS URL of simulation data, defined by
[modpoll-wot](../modpoll-wot/profile.md#simulation-data).
Version `"1"` fields:

| Field | Meaning |
| --- | --- |
| `initial` | Property-name/value static values, the default |
| `tick` | Update interval in seconds, default 1, minimum 0.001 |
| `seed` | Per-instance random seed, default 0 |
| `generators` | Property-name to generator specification |
| `bindings` | Target property to source property for synthetic loopback |
| `writePolicy` | `hold` (default) or `overwrite` for generated properties |

Simulation data carries no code. A modpoll `--export` snapshot is accepted as
well: the entry titled like the model, or the only entry, becomes `initial`;
points modpoll could not read (`null`) keep their defaults or typical values and are logged.
Scaled values are accepted when they are exact decimal multiples of the
multiplier or exactly the float modpoll exports, so a snapshot replays
unchanged.

Generators: `constant` (`value`); `sine` (`center`, `amplitude`, positive `period`);
`ramp` (`start`, `rate`, `minimum`, `maximum`, clamped to bounds);
`noise` (`minimum`, `maximum`, uniform seeded noise). Integer-property noise
uses integer sampling to preserve the full 64-bit range.
Numeric generators round to the nearest integer for integer model properties.
Boolean channels can use constant values, bindings or scripts. All updates must
satisfy the model's schema and raw encoding bounds. Unknown properties are errors.
Binding chains and cycles are rejected; use a script for ordered dependencies.

Initialization order: model defaults/type fallback → data `initial` →
CLI `--initial` → [typical values](#typical-values) of points without a value → script `initialize` → first dynamic update at elapsed 0.
Single-device startup logs include the final initialized values; raw values are
synthetic unless the contribution explicitly documents their source.

On each tick: generators → script `tick` → bindings → calculated typical values. A point that a script has set
is no longer calculated. Modbus writes validate the
whole request, then run `on_write` and bindings before responding. Invalid write
requests or failed write hooks roll back register changes. Partial register
writes re-decode every overlapping property, including properties whose first
register was not touched. Batch updates and alias constraints are checked before
commit. Bit-field updates preserve neighboring bits. Protocol writes may not
change read-only/reserved bits; a writable bit sharing a register with read-only
bits can be changed while preserving those bits. Reads that would expose a
write-only field are rejected, while FC5/6 write echoes remain supported.
Model read-only measurements may be changed internally but cannot be written by clients.
`hold` stops a generator or binding for a property after a valid client write until
restart; `overwrite` permits the next tick to replace it. Scripts define their own write
response and may deliberately overwrite values. To change any point from outside while modsim runs, also a
read-only one, use the [control interface](control-interface.md).

## Writes that modpoll decides differently

A write that succeeds on modsim is not always performed by modpoll with `--allow-write`, and the reverse. modsim
refuses a write that changes a bit of a read-only point, also when a writable point covers it, and a write across two
read blocks; modpoll can permit both. modsim accepts a write to a part of a point or register; modpoll refuses it.
See the [comparison](../modpoll/configuration.md#writes-modpoll-and-modsim).

## Local Python behaviors

```bash
uv run modsim --config examples/models/products/advantech/adam-5017uh/model.tm.json \
  --script behavior.py --allow-scripts
```

Optional synchronous hooks:

```python
def initialize(device):
    device.set("AI0_RAW", 100)


def tick(device, elapsed, dt):
    device.set("AI0_RAW", 100 + int(elapsed) % 100)


def on_write(device, changes):
    if "AO0_RAW" in changes:
        device.set("AI0_RAW", changes["AO0_RAW"])
```

Use `get(name)`, `set(name, value)` and `set_many({...})`. Batch updates validate
all values before changing cells. Hooks run on the server event loop and must not
block; async hooks are rejected. Python is ordinary local code, enabled explicitly
by `--allow-scripts`. Each device loads its own module instance. In single-device
`--config` mode, periodic behavior errors stop the server. In managed mode, an
error takes only that device offline and is reported by `ps`. SIGINT/SIGTERM
cancel updates and close the server.

The sample loopback is an explicit synthetic assumption, not a claim that real
ADAM hardware automatically connects AO to AI or DO to DI. No fault injection,
recording/replay, multi-listener runtime or remote behavior execution is included.

Prepare pinned example inputs from the repository root with
`uv run python tools/fetch-models.py`; see `examples/model-source.yaml`.
