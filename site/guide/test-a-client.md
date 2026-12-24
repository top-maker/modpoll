# Test a Modbus client

This guide goes from a simulated device to a test suite that runs in CI. The example uses
[pyModbusTCP](https://pypi.org/project/pyModbusTCP/) as the client; put your own client in its place.

The example is the directory `packages/modsim/examples/client-ci` of the
[source repository](https://github.com/top-maker/modpoll). Copy the whole directory into your project as
`modbus-client-test`, and run the commands below inside it. You need [uv](https://docs.astral.sh/uv/) and `curl`,
on Linux or macOS.

| File | Content |
| --- | --- |
| `device.tm.json` | The point table: a read-only `voltage` and a writable `setpoint` |
| `device.data.json` | The values modsim starts with |
| `requirements.txt` | modsim, the client and pytest |
| `conftest.py` | Starts modsim for each test on free ports and stops it afterwards |
| `test_client.py` | The tests |
| `github-workflow.yml` | A GitHub Actions workflow to copy |

## Install

The control interface is not in modsim 2.0.0a18. `requirements.txt` asks for a later release, so this step fails
until one is published.

```bash
sh install.sh
```

It runs:

```{literalinclude} ../../packages/modsim/examples/client-ci/install.sh
:language: sh
```

## Try the simulator

```bash
sh try-simulator.sh
```

The script starts modsim with the [control interface](../reference/modsim/control-interface.md), sets the voltage,
adds a fault, prints the values and stops modsim. It uses ports 5020 and 8080; set `MODBUS_PORT` and
`CONTROL_PORT` to use others.

```{literalinclude} ../../packages/modsim/examples/client-ci/try-simulator.sh
:language: sh
```

## Run the tests

```bash
sh run-tests.sh
```

It runs:

```{literalinclude} ../../packages/modsim/examples/client-ci/run-tests.sh
:language: sh
```

The tests cover:

- a read and a write;
- a value that changes while the client is connected;
- the four [faults](../reference/modsim/control-interface.md#simulate-faults): a late answer, an exception code,
  no answer and a closed connection, and that a refused, unanswered or cut-off write is not performed.

Each test starts its own modsim, so no value or fault carries over to the next one. To test your client, replace
`Simulator.client` in `conftest.py` and the calls in `test_client.py`, and describe your points in
`device.tm.json`. See [model-driven simulation](../reference/modsim/model-driven-simulation.md).

## Run in CI

Copy `github-workflow.yml` to `.github/workflows/` at the top of your repository. It runs the same two scripts:

```{literalinclude} ../../packages/modsim/examples/client-ci/github-workflow.yml
:language: yaml
```

## Limits

- **A passing test does not prove that the point table matches a real device.** modsim answers from the Thing
  Model you wrote. If an address, data type, byte order or scale in it is wrong, your client and the simulator can
  agree and still be wrong about the device. Check the point table against the device.
- The example uses Modbus TCP. For RTU, see [simulate a device](simulate-a-device.md#modbus-rtu); `disconnect` is
  not available on a serial port.
- The faults do not include damaged frames, wrong checksums or partial answers.
