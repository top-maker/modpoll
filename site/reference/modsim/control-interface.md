# Control interface

With `--control`, a test program can read and set the simulated values over HTTP while a Modbus client uses the
device. It can also set points that are read-only for Modbus clients, and simulate [faults](#simulate-faults). The interface works for `--config`, on TCP and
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
| `GET /devices` | Lists the running devices | `200` with `{"devices": [{"unitId": 1, "title": "Meter", "transport": "tcp", "faults": []}]}`; the transport is `tcp` or `serial`, and `faults` holds the active [faults](#simulate-faults) |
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
- **A released point follows its generator, binding, script or calculated value again,** also when a client has written it. A point
  without any of these returns to the value it had without the interface: its initial value or the last value a client wrote.

## Simulate faults

A device can answer late, answer with an exception code, give no answer or close the connection:

```bash
# The next two writes with function code 6 or 16 get exception code 6 (device busy).
curl -H "$auth" -X PUT -d '{"faults": [{"kind": "exception", "code": 6, "functionCodes": [6, 16], "count": 2}]}' \
  http://127.0.0.1:8080/devices/1/faults

# Every answer comes 2.5 seconds late, until you remove the fault.
curl -H "$auth" -X PUT -d '{"faults": [{"kind": "delay", "seconds": 2.5}]}' http://127.0.0.1:8080/devices/1/faults
curl -H "$auth" -X DELETE http://127.0.0.1:8080/devices/1/faults
```

| Request | Effect | Answer |
| --- | --- | --- |
| `PUT /devices/{unitId}/faults` | Replaces all faults of the device with the list in the body, at most 32 | `204` |
| `DELETE /devices/{unitId}/faults` | Removes all faults of the device | `204` |

| `kind` | Own field | What the client sees | Is a write performed? |
| --- | --- | --- | --- |
| `delay` | `seconds`: above 0, at most 60 | The normal answer, that much later | Yes, after the delay, also when the client has left |
| `exception` | `code`: 1 to 255 | An answer with this exception code | No |
| `no-response` | none | No answer; the connection stays open | No |
| `disconnect` | none | The TCP connection that sent the request closes without an answer | No |

Every kind takes two optional fields:

- `functionCodes`: the function codes the fault applies to, from 1 to 127. Without it, it applies to every request.
- `count`: the number of requests after which the fault ends, up to 1000000. Without it, the fault stays until you
  replace or remove it. `GET /devices` shows how many are left.

How faults apply:

- **One fault per request.** When a request arrives, the first fault in the list that matches applies and counts it.
- **Other devices keep answering normally,** also on a connection that the client shares between devices. Only
  `disconnect` ends such a connection for all of them; answers still due on it are lost.
- **Requests keep their order.** On one connection, requests to the same device that arrive during a delay wait until the
  delayed one is answered. The delay counts from the arrival of each request. Other connections do not wait.
- **Replacing or removing faults ends the waiting.** Requests that are still delayed are answered at once.
- **A reset ends the faults,** as does replacing the device with `modsim up`. Stopping modsim does not wait for a delay;
  a write that is still delayed then is not performed.

On a serial port, `disconnect` is refused; use `no-response`.

**Late answers on Modbus RTU:** RTU answers carry no transaction number. If a client stops waiting and sends its next
request, it can take the late answer for the answer to that request. A real bus behaves the same way. To avoid it, a
client can wait longer, or discard what it received before each request.

## Errors

An error answer has a JSON body with the reason, for example
`{"error": "voltage: value violates model constraints: 9999"}`. A refused request changes nothing.

| Status | Meaning |
| --- | --- |
| `400` | The body is not a JSON object, a property is unknown or given twice, a value does not fit its point, or a fault is not valid |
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
