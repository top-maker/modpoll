# Simulate a device

modsim runs simulated Modbus devices for development and integration testing. It reads profile 1.0 TM/TD input
and [simulation data](../reference/modpoll-wot/profile.md#simulation-data) (experimental), and runs independent devices on one
Modbus TCP listener. Models, simulation data, the simulator and the client stay separate. Simulation is not
evidence of physical device behavior.

## One device

```bash
modsim --config device.tm.json --port 5020 --data device.data.json
```

Without `--port`, modsim listens on 5020, so the first command needs no administrator rights; read it with
`modpoll --tcp 127.0.0.1 --tcp-port 5020`. Linux, and macOS when binding to `127.0.0.1`, reserve ports below
1024 for administrators: to listen on the standard port 502, run the command with sudo (with uvx,
`sudo "$(command -v uvx)" modsim --port 502 ...`). modsim prints the same hint when a port is refused. Windows does
not reserve these ports.

A modpoll `--export` snapshot is simulation data too, so a device read once can be replayed locally. Snapshots
hold readings of a real device; keep them on your computer:

```bash
modpoll --config device.tm.json --tcp 192.168.1.10 --once --export snapshot.json
modsim --config device.tm.json --port 5020 --data snapshot.json
```

See [model-driven simulation](../reference/modsim/model-driven-simulation.md) for the supported profile, codecs,
constraints and behavior scripts.

Without `--data`, points with a [reading tag](../reference/modpoll-wot/profile.md#reading-tags) have
[typical values](../reference/modsim/model-driven-simulation.md#typical-values) that agree with each other, such as the
voltage, current, power and energy of a meter. Other points start at zero or at the default of the model.

## Change values and simulate faults from a test

With `--control 8080`, a test program can read, set and release the points over HTTP while a Modbus client reads
the device, also the read-only ones. It can also make the device answer late, answer with an exception code, give no
answer or close the connection. See the [control interface](../reference/modsim/control-interface.md), and
[test a Modbus client](test-a-client.md) for a test suite to copy.

## Modbus RTU

`--serial pty` simulates a Modbus RTU device without hardware (Linux and macOS). modsim creates a virtual serial
cable, prints the port for the client and the matching modpoll command, and removes it on exit:

```bash
modsim --config device.tm.json --serial pty
# Virtual serial port for the client: /dev/pts/7
# Read it with: modpoll --config device.tm.json --serial /dev/pts/7 --serial-baud 9600
```

Virtual ports ignore baud rate and parity, so `--serial-baud` and `--serial-parity` only shape the printed
command. `--serial-link PATH` adds a fixed symbolic link to the client port. Pass a port name instead of `pty` to
listen on an existing serial port with those settings. Windows has no pseudo-terminals: create a virtual serial
pair with a driver such as com0com, listen on one port with `--serial COM5` and connect the client to the other.
`--serial` and `--port` are mutually exclusive.

The single-device model runtime supports TCP and Modbus RTU.

## Several devices

A managed deployment runs several devices on one listener from a YAML file and updates them while running.
`examples/deployment.yaml` in the modsim source starts two virtual ADAM devices: Unit 1 exposes ADAM-5017UH raw
inputs; Unit 2 exposes ADAM-6024 raw I/O with synthetic AO→AI and DO→DI loopback.

```bash
modsim up -f examples/deployment.yaml -d
modsim ps -f examples/deployment.yaml
modsim down -f examples/deployment.yaml
```

Managed commands require POSIX (Linux, macOS or WSL). See
[managed deployments](../reference/modsim/managed-deployments.md) for the file format, updates, logging, TD export
and Docker Compose.

## Unconfigured demo

`modsim --comm tcp --port 5020` starts the legacy demonstration datastore; all Unit IDs share its four Modbus
tables, with literal Modbus addresses:

| Table | Access | Addresses |
| --- | --- | --- |
| Coils | Read/write | 0–31 |
| Discrete inputs | Read-only | 10000–10031 |
| Input registers | Read-only | 30000–30043 |
| Holding registers | Read/write | 40000–40043 |

Coil and discrete input blocks contain 32 bits including padding. TCP and UDP use socket framing; UDP listens on loopback. TLS loads `certificates/pymodbus.crt` and
`certificates/pymodbus.key` from the working directory and does not authenticate clients. Serial supports RTU
and ASCII; physical serial hardware has not been validated by the local regression suite.
