"""Control simulated values and faults over HTTP while the devices run."""

import argparse
import asyncio
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
import hmac
from http import HTTPStatus
import ipaddress
import json
import logging
import re
import secrets
import sys
from typing import Any
from urllib.parse import unquote

from .faults import parse_faults
from .runtime import Device, RuntimeContext

LOG = logging.getLogger(__name__)

TOKEN_VARIABLE = "MODSIM_CONTROL_TOKEN"
MAX_HEAD = 16 * 1024
MAX_BODY = 64 * 1024
MAX_CONNECTIONS = 32
# Characters of an error text, which can quote the request.
MAX_REASON = 300
# The shortest token accepted when other computers can reach the interface.
MIN_REMOTE_TOKEN = 16
# Seconds a client has to send its whole request, and to take the answer.
REQUEST_TIMEOUT = 5
# How long, and how much, a refused client may go on sending, so that it reads the answer
# instead of a connection reset.
LINGER_TIMEOUT = 2
LINGER_BYTES = 1024 * 1024


@dataclass(frozen=True)
class ControlOptions:
    """Where the interface listens, and the token it asks for."""

    host: str
    port: int
    token: str = field(repr=False)
    created: bool

    @property
    def url(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"http://{host}:{self.port}"

    def print_created_token(self) -> None:
        """Show a token the user does not know yet; it goes to no logger or log file."""
        if self.created:
            print(f"Control token: {self.token}", file=sys.stderr, flush=True)


def add_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--control",
        metavar="[HOST:]PORT",
        help=(
            "start an HTTP interface that sets values and simulates faults while "
            "modsim runs; "
            "HOST defaults to 127.0.0.1. Requests need the token in the environment "
            f"variable {TOKEN_VARIABLE}; without one, modsim creates a token and "
            "prints it"
        ),
    )
    parser.add_argument(
        "--control-allow-remote",
        action="store_true",
        help=(
            "let --control listen on an address other computers can reach; needs "
            f"{TOKEN_VARIABLE}"
        ),
    )


def control_options(
    address: str | None, allow_remote: bool, environ: Mapping[str, str]
) -> ControlOptions | None:
    """Check the options before anything starts."""
    if address is None:
        if allow_remote:
            raise ValueError("--control-allow-remote requires --control")
        return None
    match = re.fullmatch(
        r"(?:(\[[^\[\]]+\]|[^\[\]:\s]+):)?([0-9]{1,5})", address, re.ASCII
    )
    if match is None or not 1 <= int(match[2]) <= 65535:
        raise ValueError(
            "--control needs [HOST:]PORT with a port between 1 and 65535, "
            "for example 8080 or [::1]:8080"
        )
    host = (match[1] or "127.0.0.1").strip("[]")
    if host.lower() == "localhost":
        host = "127.0.0.1"
    token = environ.get(TOKEN_VARIABLE, "")
    if token and not re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", token):
        raise ValueError(
            f"{TOKEN_VARIABLE} may only contain letters, digits and . _ ~ + / - "
            "with = at the end"
        )
    if not _is_loopback(host):
        if not allow_remote:
            raise ValueError(
                f"--control {address} can be reached from other computers; "
                "add --control-allow-remote if you want that"
            )
        if not token:
            raise ValueError(
                f"--control-allow-remote needs your own token in {TOKEN_VARIABLE}"
            )
        if len(token) < MIN_REMOTE_TOKEN:
            raise ValueError(
                f"--control-allow-remote needs a token of at least {MIN_REMOTE_TOKEN} "
                f"characters in {TOKEN_VARIABLE}"
            )
    return ControlOptions(
        host, int(match[2]), token or secrets.token_urlsafe(32), created=not token
    )


def _is_loopback(host: str) -> bool:
    """Whether the host is a loopback address; other names are not looked up."""
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class Refusal(Exception):
    """A request that is answered with an error and has no effect."""

    def __init__(self, status: HTTPStatus, reason: str, **headers: str) -> None:
        super().__init__(reason)
        self.status = status
        self.headers = headers


@asynccontextmanager
async def control_interface(
    options: ControlOptions | None, context: RuntimeContext, transport: str
) -> AsyncIterator[None]:
    """Serve the interface on the event loop of the devices; without options do nothing."""
    if options is None:
        yield
        return
    interface = ControlInterface(options.token, context, transport)
    try:
        server = await asyncio.start_server(
            interface.connected, options.host, options.port, limit=MAX_HEAD
        )
    except OSError as exc:
        raise OSError(
            f"Could not start the control interface on {options.url}: {exc}"
        ) from exc
    try:
        LOG.info("Control interface: %s", options.url)
        options.print_created_token()
        yield
    finally:
        server.close()
        await interface.close()


class ControlInterface:
    """One request per connection; a request takes effect without yielding to Modbus."""

    def __init__(self, token: str, context: RuntimeContext, transport: str) -> None:
        self.token = token.encode()
        self.context = context
        self.transport = transport
        self.connections: set[asyncio.Task] = set()

    async def close(self) -> None:
        for task in self.connections:
            task.cancel()
        await asyncio.gather(*self.connections, return_exceptions=True)

    async def connected(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        task = asyncio.current_task()
        if task is None or len(self.connections) >= MAX_CONNECTIONS:
            writer.transport.abort()
            return
        self.connections.add(task)
        try:
            await self.serve(reader, writer)
            writer.close()
        except (OSError, EOFError, asyncio.TimeoutError):
            writer.transport.abort()  # The client went away or takes no answer.
        except asyncio.CancelledError:
            writer.transport.abort()  # Only close() cancels a connection.
        finally:
            self.connections.discard(task)

    async def serve(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            request = await asyncio.wait_for(
                self.read_request(reader, writer), REQUEST_TIMEOUT
            )
            document = self.answer(*request)
        except asyncio.TimeoutError:
            refusal = Refusal(
                HTTPStatus.REQUEST_TIMEOUT, "the request did not arrive in time"
            )
        except Refusal as exc:
            refusal = exc
        except Exception as exc:
            if isinstance(exc, (OSError, EOFError)):
                raise
            LOG.exception("Control request failed")
            refusal = Refusal(
                HTTPStatus.INTERNAL_SERVER_ERROR, "modsim failed; see its log"
            )
        else:
            status = HTTPStatus.NO_CONTENT if document is None else HTTPStatus.OK
            await self.respond(writer, status, document, {})
            return
        reason = str(refusal)
        if len(reason) > MAX_REASON:
            reason = reason[: MAX_REASON - 3] + "..."
        await self.respond(writer, refusal.status, {"error": reason}, refusal.headers)
        writer.write_eof()
        await asyncio.wait_for(self.discard(reader), LINGER_TIMEOUT)

    async def respond(
        self,
        writer: asyncio.StreamWriter,
        status: HTTPStatus,
        document: dict | None,
        headers: dict[str, str],
    ) -> None:
        body = b"" if document is None else json.dumps(document).encode() + b"\n"
        lines = [f"HTTP/1.1 {status.value} {status.phrase}", "Connection: close"]
        if document is not None:
            lines += ["Content-Type: application/json", f"Content-Length: {len(body)}"]
        lines += [f"{name.replace('_', '-')}: {v}" for name, v in headers.items()]
        writer.write("\r\n".join([*lines, "", ""]).encode("ascii") + body)
        await asyncio.wait_for(writer.drain(), REQUEST_TIMEOUT)

    async def discard(self, reader: asyncio.StreamReader) -> None:
        left = LINGER_BYTES
        while left > 0 and (data := await reader.read(MAX_HEAD)):
            left -= len(data)

    async def read_request(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> tuple[str, str, bytes]:
        """Read one request; nothing after the header fields is read without the token."""
        try:
            head = await reader.readuntil(b"\r\n\r\n")
        except asyncio.LimitOverrunError as exc:
            raise Refusal(
                HTTPStatus.REQUEST_HEADER_FIELDS_TOO_LARGE,
                f"the header fields exceed {MAX_HEAD} bytes",
            ) from exc
        request_line, *lines = head[:-4].decode("latin-1").split("\r\n")
        fields: dict[str, list[str]] = {}
        for line in lines:
            name, _, value = line.partition(":")
            fields.setdefault(name.lower(), []).append(value.strip(" \t"))
        if not self.authorized(fields.get("authorization", [])):
            raise Refusal(
                HTTPStatus.UNAUTHORIZED,
                "send the control token in the header Authorization: Bearer TOKEN",
                WWW_Authenticate="Bearer",
            )
        parts = request_line.split(" ")
        if len(parts) != 3 or parts[2] not in ("HTTP/1.0", "HTTP/1.1"):
            raise Refusal(HTTPStatus.BAD_REQUEST, "not an HTTP/1.1 request")
        length = self.body_length(parts[0], fields)
        if length and fields.get("expect", [""])[0].lower() == "100-continue":
            writer.write(b"HTTP/1.1 100 Continue\r\n\r\n")
        try:
            body = await reader.readexactly(length)
        except asyncio.IncompleteReadError as exc:
            raise Refusal(
                HTTPStatus.BAD_REQUEST, "the body is shorter than Content-Length"
            ) from exc
        return parts[0], parts[1], body

    def authorized(self, values: list[str]) -> bool:
        if len(values) != 1:
            return False
        scheme, _, given = values[0].partition(" ")
        return scheme.lower() == "bearer" and hmac.compare_digest(
            given.strip(" ").encode("latin-1"), self.token
        )

    def body_length(self, method: str, fields: dict[str, list[str]]) -> int:
        lengths = fields.get("content-length", [])
        if "transfer-encoding" in fields or (
            method in ("PATCH", "PUT") and not lengths
        ):
            raise Refusal(
                HTTPStatus.LENGTH_REQUIRED,
                "send the body with Content-Length, not in chunks",
            )
        if not lengths:
            return 0
        if len(lengths) > 1 or not re.fullmatch(r"[0-9]+", lengths[0]):
            raise Refusal(HTTPStatus.BAD_REQUEST, "invalid Content-Length")
        digits = lengths[0].lstrip("0") or "0"
        if len(digits) > len(str(MAX_BODY)) or int(digits) > MAX_BODY:
            raise Refusal(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                f"the body exceeds {MAX_BODY} bytes",
            )
        return int(digits)

    def answer(self, method: str, target: str, body: bytes) -> dict | None:
        """Perform a request; the document to send, if any."""
        actions: dict[str, Callable[[], dict | None]]
        match [unquote(part) for part in target.split("/")]:
            case ["", "devices"]:
                actions = {"GET": self.list_devices}
            case ["", "devices", unit, "points"]:
                device = self.device(unit)
                actions = {
                    "GET": lambda: read_points(device),
                    "PATCH": lambda: set_points(device, body),
                    "DELETE": lambda: device.release(device.members),
                }
            case ["", "devices", unit, "points", name]:
                device = self.device(unit)
                if name not in device.members:
                    raise Refusal(
                        HTTPStatus.NOT_FOUND, f"{device.name}: unknown property {name}"
                    )
                actions = {"DELETE": lambda: device.release([name])}
            case ["", "devices", unit, "faults"]:
                device = self.device(unit)
                actions = {
                    "PUT": lambda: set_faults(device, body, self.transport),
                    "DELETE": lambda: device.faults.replace([]),
                }
            case _:
                raise Refusal(HTTPStatus.NOT_FOUND, "no such path")
        if method not in actions:
            raise Refusal(
                HTTPStatus.METHOD_NOT_ALLOWED,
                f"use {' or '.join(actions)} here",
                Allow=", ".join(actions),
            )
        return actions[method]()

    def device(self, unit: str) -> Device:
        for unit_id, device in self.context.devices.items():
            if str(unit_id) == unit:
                return device
        raise Refusal(HTTPStatus.NOT_FOUND, f"no running device has Unit ID {unit}")

    def list_devices(self) -> dict:
        return {
            "devices": [
                {
                    "unitId": device.unit_id,
                    "title": device.name,
                    "transport": self.transport,
                    "faults": [fault.document() for fault in device.faults.active],
                }
                for device in self.context.devices.values()
            ]
        }


def read_points(device: Device) -> dict:
    values: dict[str, Any] = {}
    for name in device.members:
        try:
            values[name] = device.visible(name)
        except ValueError:
            values[name] = None
    return values


def unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    document: dict[str, Any] = {}
    for name, value in pairs:
        if name in document:
            raise Refusal(HTTPStatus.BAD_REQUEST, f"{name}: given more than once")
        document[name] = value
    return document


def check_shape(device: Device, values: dict[str, Any]) -> None:
    """Refuse nested and long values before the costly check against the model."""
    for name, value in values.items():
        if isinstance(value, dict) or (
            isinstance(value, list) and any(isinstance(v, (dict, list)) for v in value)
        ):
            raise ValueError(f"{name}: expected a single value or a flat list")
        codec = device.codecs.get(name)
        # A cell holds at most two characters or one list item.
        if codec and isinstance(value, (str, list)) and len(value) > codec.span * 2:
            raise ValueError(f"{name}: the value is too long")


def read_object(body: bytes, content: str) -> dict[str, Any]:
    try:
        document = json.loads(body.decode("utf-8"), object_pairs_hook=unique_keys)
    except (ValueError, RecursionError) as exc:
        raise Refusal(HTTPStatus.BAD_REQUEST, "the body is not valid JSON") from exc
    if not isinstance(document, dict):
        raise Refusal(HTTPStatus.BAD_REQUEST, f"the body must be an object {content}")
    return document


def set_faults(device: Device, body: bytes, transport: str) -> None:
    document = read_object(body, "with the list faults")
    try:
        device.faults.replace(parse_faults(document, transport))
    except ValueError as exc:
        raise Refusal(HTTPStatus.BAD_REQUEST, str(exc)) from exc


def set_points(device: Device, body: bytes) -> None:
    values = read_object(body, "of property names")
    try:
        check_shape(device, values)
        device.force(values)
    except (ValueError, TypeError, OverflowError) as exc:
        raise Refusal(HTTPStatus.BAD_REQUEST, str(exc)) from exc
