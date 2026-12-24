"""Use the installed modpoll and modsim with local files only; standard library only.

``mise run offline:test`` runs this inside a container that has no network but
loopback. It first tries to reach outside addresses and stops with exit code
REACHABLE when one answers, or UNKNOWN when the result does not show isolation.
"""

import errno
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

from modpoll_wot import NAMESPACE, PROFILE_VERSION

REACHABLE = 3
UNKNOWN = 4
OUTSIDE = (("1.1.1.1", 443), ("8.8.8.8", 443))
NO_ROUTE = {errno.ENETUNREACH, errno.EHOSTUNREACH}
# Each command takes about a second. Longer means it waited for something to time out.
LIMIT = 10
PORT = 5020


def point(kind, address, quantity=1):
    form = {
        "op": "readproperty",
        "modv:entity": "HoldingRegister",
        "modv:address": address,
        "modv:quantity": quantity,
        "modv:type": "xsd:" + kind,
    }
    return {"type": "integer", "readOnly": True, "forms": [form]}


MODEL = {
    "@context": [
        "https://www.w3.org/2022/wot/td/v1.1",
        {
            "modpoll": NAMESPACE,
            "modv": "https://www.w3.org/2019/wot/modbus",
            "xsd": "http://www.w3.org/2001/XMLSchema#",
        },
    ],
    "@type": "tm:ThingModel",
    "title": "offline-meter",
    "modpoll:version": PROFILE_VERSION,
    "properties": {
        "STATUS": point("unsignedShort", 0),
        "ENERGY": point("unsignedInt", 1, 2),
    },
    "modpoll:acquisition": [
        {
            "modv:entity": "HoldingRegister",
            "modv:address": 0,
            "modv:quantity": 3,
            "modpoll:members": ["STATUS", "ENERGY"],
        }
    ],
}
VALUES = {"STATUS": 4660, "ENERGY": 12345678}


def require_isolation():
    for host, port in OUTSIDE:
        try:
            socket.create_connection((host, port), timeout=3).close()
        except ConnectionRefusedError:
            pass
        except OSError as error:
            if error.errno in NO_ROUTE:
                continue
            print(f"offline: cannot tell whether {host}:{port} is reachable: {error}")
            sys.exit(UNKNOWN)
        print(f"offline: the outside address {host}:{port} can be reached")
        sys.exit(REACHABLE)
    print("offline: outside addresses are unreachable")


def modpoll(model, *options):
    command = ["modpoll", "--config", str(model), "--tcp", "127.0.0.1"]
    command += ["--tcp-port", str(PORT), *options]
    started = time.monotonic()
    result = subprocess.run(command, capture_output=True, text=True, timeout=LIMIT)
    if result.returncode:
        sys.exit(
            f"offline: {' '.join(command)} failed:\n{result.stdout}{result.stderr}"
        )
    print(f"offline: {' '.join(options)} in {time.monotonic() - started:.1f}s")
    return result.stdout + result.stderr


def serve(model, data, log):
    command = ["modsim", "--config", str(model), "--data", str(data)]
    command += ["--bind", "127.0.0.1", "--port", str(PORT)]
    with log.open("w") as output:
        server = subprocess.Popen(command, stdout=output, stderr=output)
    deadline = time.monotonic() + LIMIT
    while server.poll() is None and time.monotonic() < deadline:
        try:
            socket.create_connection(("127.0.0.1", PORT), timeout=1).close()
            return server
        except OSError:
            time.sleep(0.05)
    server.kill()
    server.wait()
    sys.exit(f"offline: modsim did not start:\n{log.read_text()}")


def stop(server):
    server.terminate()
    server.wait(timeout=LIMIT)


def exported(path):
    values = json.loads(path.read_text())["offline-meter"]
    got = {name: values.get(name) for name in VALUES}
    if got != VALUES:
        sys.exit(f"offline: {path.name} holds {got}, expected {VALUES}")


def exercise():
    """Read, export, report, simulate and replay with the installed `modpoll` and `modsim`."""
    with tempfile.TemporaryDirectory() as work:
        work = Path(work)
        model = work / "model.tm.json"
        model.write_text(json.dumps(MODEL))
        data = work / "data.json"
        data.write_text(json.dumps({"version": "1", "initial": VALUES}))
        snapshot = work / "snapshot.json"
        report = work / "report.json"

        server = serve(model, data, work / "simulate.log")
        try:
            output = modpoll(model, "--once")
            missing = [
                str(value) for value in VALUES.values() if str(value) not in output
            ]
            if missing:
                sys.exit(f"offline: the reading does not show {missing}:\n{output}")
            modpoll(model, "--once", "--export", str(snapshot))
            exported(snapshot)
            modpoll(model, "--report", str(report))
            summary = json.loads(report.read_text())
            unread = [p for p in summary["points"] if p["read"] != "ok"]
            if len(summary["points"]) != len(VALUES) or unread:
                sys.exit(
                    f"offline: the report does not show every point read: {summary}"
                )
        finally:
            stop(server)

        server = serve(model, snapshot, work / "replay.log")
        try:
            replayed = work / "replayed.json"
            modpoll(model, "--once", "--export", str(replayed))
            exported(replayed)
        finally:
            stop(server)
    print("offline: reading, export, report, simulation and replay work")


def main():
    require_isolation()
    exercise()


if __name__ == "__main__":
    main()
