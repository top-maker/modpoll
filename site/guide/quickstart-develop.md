# Quickstart: develop without the device

Develop a Modbus client, such as SCADA software, against a simulated product on your own computer.

This page holds for **modsim @tested-modsim@** with the Thing Model of
[catalog commit `@catalog-commit@`](https://github.com/top-maker/open-modbus-catalog/tree/@catalog-commit@/products)
and **pyModbusTCP 0.3.1** as the client. Keep modsim and the commit together: other versions may refuse the model. The
other pages of this site hold from modsim @modsim-version@.

A client that agrees with the simulator does not prove that the point table is right for a real device: the simulator
answers from that table. Check the values against the device.

## Install

Install [uv](https://docs.astral.sh/uv/getting-started/installation/). It downloads and runs the simulator and the
client. You need an internet connection, and no clone or account. Commands work in a Linux or macOS shell and in
Windows PowerShell. Run them in an empty directory, and save the files of this page there with a text editor.

## Start a simulated device

The product is the Siemens SENTRON PAC2200, a power meter. Choose the voltage it measures: save this as `data.json`.

% file: data.json
```json
{"version": "1", "initial": {"VOLTAGE_L1_N": 230.5}}
```

In one terminal, start the simulator and leave it running (Ctrl+C stops it):

% background: listening on 5020
```bash
uvx modsim==@tested-modsim@ --config https://raw.githubusercontent.com/top-maker/open-modbus-catalog/@catalog-commit@/products/siemens/pac2200/model.tm.json --data data.json
```

To simulate another value, change the file and restart the simulator.

## Read it with your own client

The [model](https://github.com/top-maker/open-modbus-catalog/blob/@catalog-commit@/products/siemens/pac2200/model.tm.json)
says that `VOLTAGE_L1_N` is a 32-bit float in the two holding registers from address 1 (zero-based, as sent on the
wire), high word first. Save this as `read_device.py`:

% file: read_device.py
```python
import struct

from pyModbusTCP.client import ModbusClient

client = ModbusClient(host="127.0.0.1", port=5020, unit_id=1)
registers = client.read_holding_registers(1, 2)
if registers is None:
    raise SystemExit(f"read failed: {client.last_error_as_txt}")
value = struct.unpack(">f", struct.pack(">HH", *registers))[0]
print(f"registers: {registers}")
print(f"VOLTAGE_L1_N = {value} V")
```

In a second terminal, in the same directory, run it:

% run
```bash
uv run --with "pyModbusTCP==0.3.1" python read_device.py
```

It prints the raw registers and the value they stand for:

% output
```text
registers: [17254, 32768]
VOLTAGE_L1_N = 230.5 V
```

The registers are the two halves of the float, `0x4366` and `0x8000`. A client that takes the low word first gets a
meaningless number instead of 230.5.

## Use your software, then the device

1. Point your own software at `127.0.0.1`, port 5020, Unit ID 1, and read the same registers.
2. For the real device, change only the address: its IP address, port (usually 502) and Unit ID.
3. Compare what your software shows with the display of the device. The model was written from the manufacturer's
   documents, which do not state the word order, and no device was read on hardware.

## Faults and CI

[Test a Modbus client](test-a-client.md) makes the simulator answer late, with an exception or not at all, changes
values while your client is connected, and runs these tests in CI. It needs **modsim 2.0.0a19 or later**, and so does
the [control interface](../reference/modsim/control-interface.md) it uses. That version is newer than the one of this
page and was not published when this page was written: do not expect its commands to work with modsim
@tested-modsim@.

## Next

- Other products: [the catalog at this commit](https://github.com/top-maker/open-modbus-catalog/tree/@catalog-commit@/products).
- [Simulate a device](simulate-a-device.md): more options and Modbus RTU. It holds from modsim @modsim-version@.
