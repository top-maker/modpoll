"""Start test listeners on ports the operating system assigns, retrying on a race.

modsim takes its port on the command line or in a deployment file, so a test asks the
operating system for a free port (bind to port 0) and hands that port to modsim. Another
socket can take the port before modsim binds it, for example a client whose ephemeral
source port is that number. When the listener then fails to bind, the test starts it
again on a new port instead of failing.
"""

from collections.abc import Callable
from pathlib import Path
import re
import socket
import subprocess
import time
from typing import IO, Any, TypeVar

import pytest

T = TypeVar("T")

# modsim's own messages for a listener that could not bind, and the operating system's.
LISTENER_TAKEN = re.compile(
    r"Could not start Modbus \w+ listener|cannot listen on|address already in use"
    r"|only one usage of each socket address",
    re.IGNORECASE,
)


class PortTaken(Exception):
    """The listener could not bind its port because another socket took it first."""


def os_assigned_port(kind: int = socket.SOCK_STREAM) -> int:
    """A loopback port the operating system just handed out and released."""
    with socket.socket(socket.AF_INET, kind) as reservation:
        reservation.bind(("127.0.0.1", 0))
        return reservation.getsockname()[1]


def on_free_port(
    start: Callable[[int], T], *, kind: int = socket.SOCK_STREAM, attempts: int = 5
) -> T:
    """Call ``start(port)`` on an assigned port, again on a new one while it raises PortTaken."""
    failures = []
    for _ in range(attempts):
        try:
            return start(os_assigned_port(kind))
        except PortTaken as exc:
            failures.append(str(exc))
    pytest.fail(
        f"the listener lost its port on all {attempts} attempts:\n"
        + "\n".join(failures)
    )


def raise_if_taken(output: str) -> None:
    """Raise PortTaken when a listener's output says its port was in use."""
    if LISTENER_TAKEN.search(output):
        raise PortTaken(output)


def accepts(port: int, timeout: float = 0.2) -> bool:
    """Whether a listener accepts a TCP connection on the loopback port.

    A connection to a port nobody listens on can connect to itself when its ephemeral
    source port is the same number; that is not a listener.
    """
    try:
        stream = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    except OSError:
        return False
    with stream:
        return stream.getsockname() != stream.getpeername()


def read_log(log: IO[str]) -> str:
    log.flush()
    log.seek(0)
    return log.read()


def wait_until_serving(
    process: subprocess.Popen,
    log: IO[str],
    port: int,
    ready: Callable[[int], bool] = accepts,
    timeout: float = 10,
) -> None:
    """Wait until ``ready(port)``; raise PortTaken when the process could not bind it.

    The process writes its output to ``log``, a file opened for reading and writing.
    Any other early exit or a timeout fails the test with that output.
    """
    deadline = time.monotonic() + timeout
    while True:
        if process.poll() is not None:
            output = read_log(log)
            raise_if_taken(output)
            pytest.fail(output or f"the listener exited with {process.returncode}")
        if ready(port):
            return
        if time.monotonic() >= deadline:
            process.kill()
            process.wait(timeout=5)
            pytest.fail(read_log(log) or f"the listener did not start on port {port}")
        time.sleep(0.05)


def serve(
    command: Callable[[int], list[str]],
    log_path: Path,
    *,
    ready: Callable[[int], bool] = accepts,
    kind: int = socket.SOCK_STREAM,
    timeout: float = 10,
    **popen: Any,
) -> tuple[subprocess.Popen, int]:
    """Run ``command(port)`` on an assigned port until ``ready(port)``.

    The process writes its output to ``log_path``; a retry overwrites it.
    Returns the running process and its port.
    """

    def start(port: int) -> tuple[subprocess.Popen, int]:
        with log_path.open("w+") as log:
            process = subprocess.Popen(command(port), stdout=log, stderr=log, **popen)
            wait_until_serving(process, log, port, ready, timeout)
        return process, port

    return on_free_port(start, kind=kind)
