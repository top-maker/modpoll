# Quickstart: read a device

Read a simulated product on your own computer, then change the command for your device.

This page holds for **modpoll @tested-modpoll@** and **modsim @tested-modsim@** with the Thing Models of
[catalog commit `@catalog-commit@`](https://github.com/top-maker/open-modbus-catalog/tree/@catalog-commit@/products).
Keep them together: other tool versions may refuse these models. The other pages of this site hold from modpoll
@modpoll-version@ and modsim @modsim-version@.

A reading that agrees with the simulator does not prove that a point table is right for a real device: both use the
same model. Check the values against the device.

## Install

Install [uv](https://docs.astral.sh/uv/getting-started/installation/). Its `uvx` command downloads a tool and runs it
without installing it. You need an internet connection, and no clone or account. Commands work in a Linux or macOS
shell and in Windows PowerShell, except where noted. Run them in an empty directory.

To keep modpoll installed, so that `modpoll` replaces `uvx modpoll==@tested-modpoll@`:

% not-run: changes the tools installed for the user; the uvx commands below run the same version
```bash
uv tool install "modpoll==@tested-modpoll@"
```

## Read a simulated device over Modbus TCP

The product is the Advantech ADAM-5017UH, an analog input module. In one terminal, start the simulator and leave it
running (Ctrl+C stops it):

% background: listening on 5020
```bash
uvx modsim==@tested-modsim@ --config https://raw.githubusercontent.com/top-maker/open-modbus-catalog/@catalog-commit@/products/advantech/adam-5017uh/model.tm.json --data https://raw.githubusercontent.com/top-maker/open-modbus-catalog/@catalog-commit@/products/advantech/adam-5017uh/model.data.json
```

In a second terminal, read the device once:

% run
```bash
uvx modpoll==@tested-modpoll@ --once --tcp 127.0.0.1 --tcp-port 5020 --config https://raw.githubusercontent.com/top-maker/open-modbus-catalog/@catalog-commit@/products/advantech/adam-5017uh/model.tm.json
```

The table has eight channels with the raw value of the simulation data:

% output
```text
Device: Advantech ADAM-5017UH
| Point   | Value | Unit  |
| AI0_RAW |  4660 | count |
| AI7_RAW |  4660 | count |
```

## Read a simulated device over Modbus RTU

**Linux and macOS only:** Windows has no virtual serial port of this kind. The product is the Eastron SDM72D-M-2
energy meter. In another terminal, in the same directory, start it on a virtual serial port:

% background: Read it with:
```bash
uvx modsim==@tested-modsim@ --config https://raw.githubusercontent.com/top-maker/open-modbus-catalog/@catalog-commit@/products/eastron/sdm72d-m-2/model.tm.json --data https://raw.githubusercontent.com/top-maker/open-modbus-catalog/@catalog-commit@/products/eastron/sdm72d-m-2/model.data.json --serial pty --serial-link ./ttySIM
```

Read it through the port:

% run
```bash
uvx modpoll==@tested-modpoll@ --once --serial ./ttySIM --serial-baud 9600 --config https://raw.githubusercontent.com/top-maker/open-modbus-catalog/@catalog-commit@/products/eastron/sdm72d-m-2/model.tm.json
```

Among the values are:

% output
```text
| V_L1_N              |   230.2 | V     |
| FREQUENCY           |   50.01 | Hz    |
| E_IMPORT            | 12345.6 | kWh   |
```

## Read your device

Keep the model that matches your device and replace the connection. The ADAM-5017UH model is for a module in slot 0 of
an ADAM-5000/TCP or ADAM-5000L/TCP base; for another slot, save a copy of the model, add 8 times the slot number to
every `modv:address` and give that file to `--config`.

For Modbus TCP, give the address, port and Unit ID of the device:

% not-run: needs a real device
```bash
uvx modpoll==@tested-modpoll@ --once --tcp 192.168.1.10 --tcp-port 502 --unit-id 1 --config https://raw.githubusercontent.com/top-maker/open-modbus-catalog/@catalog-commit@/products/advantech/adam-5017uh/model.tm.json
```

For Modbus RTU, give the serial port (such as `COM3` on Windows), the settings and the Unit ID of the device:

% not-run: needs a real device and a serial adapter
```bash
uvx modpoll==@tested-modpoll@ --once --serial /dev/ttyUSB0 --serial-baud 9600 --serial-parity none --unit-id 1 --config https://raw.githubusercontent.com/top-maker/open-modbus-catalog/@catalog-commit@/products/eastron/sdm72d-m-2/model.tm.json
```

Without `--once`, modpoll reads again every 10 seconds (`--rate`) until you stop it.

## Get JSON

`--export` also writes the values to a file. With the first simulator still running:

% run
```bash
uvx modpoll==@tested-modpoll@ --once --tcp 127.0.0.1 --tcp-port 5020 --config https://raw.githubusercontent.com/top-maker/open-modbus-catalog/@catalog-commit@/products/advantech/adam-5017uh/model.tm.json --export reading.json
```

% run
```bash
cat reading.json
```

The file has one object for each device, with these lines among others:

% output
```text
  "Advantech ADAM-5017UH": {
    "AI0_RAW": 4660,
```

## Next

- Other products: [the catalog at this commit](https://github.com/top-maker/open-modbus-catalog/tree/@catalog-commit@/products).
- [Read a device](read-a-device.md): more options, serial settings and MQTT. It holds from modpoll @modpoll-version@,
  which may not read the catalog models of this page.
- modpoll @tested-modpoll@, the version of this page, writes over MQTT without a switch: do not connect it to a
  broker that others can publish to. From modpoll 2.0.0a17, writing is off unless you add `--allow-write`; that
  version was not published when this page was written.
