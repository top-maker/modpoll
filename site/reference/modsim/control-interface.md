# Control interface

With `--control`, a test program can read and set the simulated values over HTTP while a Modbus client uses the
device. It can also set points that are read-only for Modbus clients. The interface works for `--config`, on TCP and
on a serial port, and for `modsim up`. Without `--control` no such port is open.

## Start

```bash
export MODSIM_CONTROL_TOKEN=choose-a-long-random-token
modsim --config device.tm.json --port 5020 --control 8080
```

`--control 8080` listens on `127.0.0.1` only. Write `HOST:PORT` for another address, and `[::1]:8080` for IPv6.

Every request needs the token. If `MODSIM_CONTROL_TOKEN` is not set, modsim creates a token at each start and prints
it once as `Control token: ...` on standard error; `modsim up -d` prints it in your terminal, not in the deployment log.

For a deployment, the option belongs to the command that starts it. To add the interface to a running deployment, run
`modsim down`, then `modsim up --control 8080`.

## Set, read and release points

These commands use the property names of the Thing Model:

```bash
auth="Authorization: Bearer $MODSIM_CONTROL_TOKEN"

curl -H "$auth" http://127.0.0.1:8080/devices
curl -H "$auth" http://127.0.0.1:8080/devices/1/points
curl -H "$auth" -X PATCH -d '{"voltage": 253.1, "current": 0}' http://127.0.0.1:8080/devices/1/points
curl -H "$auth" -X DELETE http://127.0.0.1:8080/devices/1/points/voltage
curl -H "$auth" -X DELETE http://127.0.0.1:8080/devices/1/points
```

The number in the path is the Unit ID.

| Request | Effect | Answer |
| --- | --- | --- |
| `GET /devices` | Lists the running devices | `200` with `{"devices": [{"unitId": 1, "title": "Meter", "transport": "tcp"}]}`; the transport is `tcp` or `serial` |
| `GET /devices/{unitId}/points` | Reads all points | `200` with an object of property names and current values |
| `PATCH /devices/{unitId}/points` | Sets the points in the body, an object of property names and values | `204` |
| `DELETE /devices/{unitId}/points/{name}` | Releases one point | `204` |
| `DELETE /devices/{unitId}/points` | Releases all points of the device | `204` |

Write special characters of a property name in a path in percent encoding, such as `%20` for a space.

When the answer arrives, the change is complete: the next Modbus request sees it.

- **Setting is all or nothing.** Each value must fit its point, as with `--initial`. If one does not, no value changes.
- **A set point keeps its value** until you release it, set it again, a Modbus client writes it, or the device is
  reset or replaced. Generators, bindings and scripts do not change it.
- **Other points do not change with it.** A point bound to a set point keeps following the simulated value, and
  scripts do not see the set value.
- **A released point follows its generator, binding or script again,** also when a client has written it. A point
  without any of these returns to the value it had without the interface: its initial value or the last value a client wrote.

## Errors

An error answer has a JSON body with the reason, for example
`{"error": "voltage: value violates model constraints: 9999"}`. A refused request changes nothing.

| Status | Meaning |
| --- | --- |
| `400` | The body is not a JSON object, a property is unknown or given twice, or a value does not fit its point |
| `401` | The token is missing or wrong |
| `404` | No running device has this Unit ID, or the path or the released property does not exist |
| `405` | The path does not support this method |
| `408` | The request did not arrive within 5 seconds |
| `411` | The body has no `Content-Length`; chunked bodies are not supported |
| `413` | The body is larger than 64 KiB |
| `431` | The header fields are larger than 16 KiB |

Each connection carries one request, and 32 connections can be open at the same time. The interface sends no CORS
headers, so web pages from other addresses cannot use it.

## Access from other computers and containers

modsim refuses an address other than loopback unless you add `--control-allow-remote` and set your own token of
at least 16 characters in `MODSIM_CONTROL_TOKEN`. The connection is not encrypted: anyone who can read the network traffic can read the token.
Use this only on a network you trust.

A container needs it, because a published port does not reach the loopback address inside the container. Publish the
port on the loopback address of the host to keep other computers out:

```yaml
services:
  modsim:
    command: ["python", "-m", "modsim", "up", "-f", "/app/deployment.yaml", "--control", "0.0.0.0:8080", "--control-allow-remote"]
    environment:
      MODSIM_CONTROL_TOKEN: ${MODSIM_CONTROL_TOKEN:?set a token}
    ports:
      - "127.0.0.1:5020:5020"
      - "127.0.0.1:8080:8080"
```

Other containers in the same Compose network reach it at `http://modsim:8080` without a published port.
