# Read a device

modpoll reads the device that a Thing Model describes. `--config` takes a local TM/TD file or an HTTPS URL;
see [configuration](../reference/modpoll/configuration.md). Each
model describes one device; pass several `--config` paths for several devices. All options are listed in the
[command-line reference](../reference/modpoll/cli.md).

## Examples

Connect to a Modbus TCP device:

```bash
modpoll --tcp 192.168.1.10 --config examples/modsim.tm.json
```

Connect to a Modbus serial device:

```bash
modpoll --serial /dev/ttyUSB0 --serial-baud 9600 --config examples/modsim.tm.json
```

Connect to a Modbus TCP device and publish the data to a remote MQTT broker:

```bash
modpoll --tcp 192.168.1.10 --config examples/modsim.tm.json --mqtt-host broker.emqx.io
```

This only publishes. Anyone can use a public broker, so never add `--allow-write` with one: every client could then
write to your device. See [MQTT writes](#mqtt-writes).

Give the MQTT password in the environment variable `MODPOLL_MQTT_PASSWORD`. `--mqtt-pass` takes precedence over it,
but arguments are visible in the process list.

Connect to a Modbus TCP device and export a local JSON snapshot:

```bash
modpoll --tcp 127.0.0.1 --tcp-port 5020 --config examples/modsim.tm.json --export data.json
```

Replay an exported snapshot with modsim on this computer. A snapshot is
[simulation data](../reference/modpoll-wot/profile.md#simulation-data) as it stands; points that were not read
keep their defaults. It holds readings of a real device, so keep it local:

```bash
modpoll --once --tcp 192.168.1.10 --config examples/modsim.tm.json --export snapshot.json
modsim --config examples/modsim.tm.json --port 5020 --data snapshot.json
```

## Value rendering

The terminal table, the MQTT payload and the JSON snapshot show one number for one reading. The default
`--precision auto` keeps the precision the source data carries:

- A register value with a `modpoll:multiplier` or a `modpoll:valueOffset` is shown as its exact decimal, so `2301` scaled by `0.1` reads
  `230.1` rather than `230.10000000000002`.
- A `float16` or `float32` register is shown as the shortest decimal that reads back as the same value at that
  width, so `12.34` stays `12.34`.
- A `float64` register keeps its full value.
- Integers, booleans and strings are shown unchanged.

An explicit `--precision N` rounds every float to at most `N` decimals:

```bash
modpoll --tcp 192.168.1.10 --config examples/modsim.tm.json --precision 2
```

Rounding a scaled reading can change the raw register value it names. The exported snapshot doubles as modsim
simulation data, so modpoll logs a warning when that happens. The value is still written as asked for.

## Framers and transports

- Serial (`--serial`, alias `--rtu`) supports the framers `rtu` and `ascii` (for example
  `--serial ... --framer ascii`). With `--framer default`, pymodbus uses RTU. The binary framer was removed in
  pymodbus 3.9. pyserial URLs such as `socket://host:port` and `rfc2217://host:port` work for serial-over-TCP
  tunnels.
- TCP and UDP (`--tcp`, `--udp`) use the `socket` framer; other framers are rejected.

## MQTT data

The default topics use the model's `title`: `modpoll/<title>/data` for samples and `modpoll/<title>/set` for
write commands. The publish, subscribe and diagnostics topic patterns are configurable.

Points that fail in a poll cycle are omitted from the MQTT output and written as `null` in the JSON snapshot.
Snapshots from several configuration files are combined and replaced atomically. With `--timestamp`, the
timestamp is the start of the poll cycle in Unix seconds; a device with a point named `timestamp` cannot use it.

## MQTT writes

modpoll does not write to a device unless you start it with `--allow-write`:

```bash
modpoll --tcp 192.168.1.10 --config meter.csv --mqtt-host broker.example.com --allow-write
```

```{warning}
With `--allow-write`, every client that may publish to the set topic can write to the device. Restrict publishing
on `modpoll/+/set` in the access control of the broker, or use a broker that only trusted clients can reach.
```

Publish a command to `modpoll/<title>/set`. It carries a literal Modbus address and raw values:

```json
{"object_type": "holding_register", "address": 40000, "value": 432}
```

- `object_type` is `coil` or `holding_register`.
- `value` is 0, 1, `true` or `false` for a coil, and an unsigned 16-bit number for a register. A list of 1–123
  numbers writes that many registers in one request.

A command is performed only when it stays inside points declared writable: `w` or `rw` in the fifth column of a CSV
configuration, or no `readOnly: true` in a Thing Model.

- Every register of the command must belong to writable points with all its bits. A read-only point over the same
  register does not prevent the write.
- A point that spans several registers must be written completely, in one command.
- If only some bits of a register are declared writable, the command is refused, because it would write the whole
  register. [What to do](migrate-from-v1-csv.md#writing-through-mqtt).

A refused command sends nothing to the device; the log names the device, the table, the address and the reason.
Malformed or oversized commands, ambiguous device names and retained messages are refused too. At start, modpoll
logs whether writing is on and how many points are writable.

With QoS 1 or 2 and a fixed client ID (`--mqtt-clientid`, or the host name if you give none), the broker can keep the
session. It then delivers commands that were published **while modpoll was not connected**, and modpoll performs them
if it runs with `--allow-write`. Use QoS 0 if old commands must not be performed. Configure the broker not to retain
messages on the set topic: it may clear the retained flag when it forwards a message. No QoS makes a write exactly
once.

A command that modsim accepts may be refused here, and the reverse. See
[Differences between modpoll and modsim](../reference/modpoll/configuration.md#writes-modpoll-and-modsim).
