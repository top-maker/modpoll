"""Faults on request: late, missing and exception answers, and dropped connections."""

import asyncio
import logging
from contextlib import suppress
from dataclasses import dataclass, replace
from typing import Any

from pymodbus.constants import ExcCodes
from pymodbus.exceptions import ModbusIOException, NoSuchIdException
from pymodbus.pdu import ExceptionResponse, ModbusPDU
from pymodbus.server.requesthandler import ServerRequestHandler
from pymodbus.transaction import TransactionManager
from pymodbus.transport import CommType

LOG = logging.getLogger(__name__)

MAX_FAULTS = 32
MAX_SECONDS = 60
MAX_COUNT = 1_000_000
# The fields that each kind needs besides the optional ones of every kind.
KINDS: dict[str, tuple[str, ...]] = {
    "delay": ("seconds",),
    "exception": ("code",),
    "no-response": (),
    "disconnect": (),
}


@dataclass(frozen=True)
class Fault:
    """What happens to matching requests; ``count`` is how many are left."""

    kind: str
    seconds: float = 0
    code: int = 0
    function_codes: tuple[int, ...] = ()
    count: int | None = None

    def document(self) -> dict[str, Any]:
        document: dict[str, Any] = {"kind": self.kind}
        for name in KINDS[self.kind]:
            document[name] = getattr(self, name)
        if self.function_codes:
            document["functionCodes"] = list(self.function_codes)
        if self.count is not None:
            document["count"] = self.count
        return document


class Faults:
    """The active faults of one device."""

    def __init__(self) -> None:
        self.active: list[Fault] = []
        # Set when these faults are replaced, so that no request keeps waiting for them.
        self.replaced = asyncio.Event()

    def replace(self, faults: list[Fault]) -> None:
        self.active = faults
        self.replaced.set()
        self.replaced = asyncio.Event()

    def take(self, function_code: int) -> Fault | None:
        """The fault for a request that just arrived; it counts the request."""
        for index, fault in enumerate(self.active):
            if fault.function_codes and function_code not in fault.function_codes:
                continue
            if fault.count == 1:
                del self.active[index]
            elif fault.count is not None:
                self.active[index] = replace(fault, count=fault.count - 1)
            return fault
        return None


def parse_faults(document: dict[str, Any], transport: str) -> list[Fault]:
    for name in document:
        if name != "faults":
            raise ValueError(f"unknown field {name}")
    if "faults" not in document:
        raise ValueError("the body needs the list faults")
    items = document["faults"]
    if not isinstance(items, list):
        raise ValueError("faults: expected a list")
    if len(items) > MAX_FAULTS:
        raise ValueError(f"faults: a device takes at most {MAX_FAULTS}")
    faults = []
    for index, item in enumerate(items):
        try:
            faults.append(parse_fault(item, transport))
        except ValueError as exc:
            raise ValueError(f"faults[{index}]: {exc}") from exc
    return faults


def parse_fault(item: Any, transport: str) -> Fault:
    if not isinstance(item, dict):
        raise ValueError("expected an object")
    kind = item.get("kind")
    if not isinstance(kind, str) or kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}")
    for name in item:
        if name not in ("kind", "functionCodes", "count", *KINDS[kind]):
            raise ValueError(f"unknown field {name} for {kind}")
    if kind == "disconnect" and transport != "tcp":
        raise ValueError(
            "disconnect needs a TCP connection; use no-response on a serial port"
        )
    seconds: Any = item.get("seconds")
    if kind == "delay" and not (
        type(seconds) in (int, float) and 0 < seconds <= MAX_SECONDS
    ):
        raise ValueError(f"seconds must be a number above 0, at most {MAX_SECONDS}")
    if kind == "exception" and not whole(item.get("code"), 255):
        raise ValueError("code must be a whole number from 1 to 255")
    if "count" in item and not whole(item["count"], MAX_COUNT):
        raise ValueError(f"count must be a whole number from 1 to {MAX_COUNT}")
    codes = item.get("functionCodes", [1])
    if not (
        isinstance(codes, list)
        and 1 <= len(codes) <= 127
        and all(whole(code, 127) for code in codes)
    ):
        raise ValueError("functionCodes must be a list of whole numbers from 1 to 127")
    return Fault(
        kind,
        seconds=item.get("seconds", 0),
        code=item.get("code", 0),
        function_codes=tuple(item.get("functionCodes", ())),
        count=item.get("count"),
    )


def whole(value: Any, maximum: int) -> bool:
    return type(value) is int and 1 <= value <= maximum


class UnreadableRequest(ModbusPDU):
    """A request with a function or content that pymodbus cannot decode."""

    def __init__(self, function_code: int, dev_id: int, transaction_id: int) -> None:
        super().__init__(dev_id=dev_id, transaction_id=transaction_id)
        self.function_code = function_code

    async def datastore_update(self, context: Any, device_id: int) -> ModbusPDU:
        # Function code 0 is what pymodbus itself answers here.
        return ExceptionResponse(0, ExcCodes.ILLEGAL_FUNCTION)


class RequestHandler(ServerRequestHandler):
    """One connection, or the serial port, of a server whose context is a RuntimeContext.

    A request meets its fault once, when it arrives and before the data store. Requests
    of a connection to the same device are answered in the order of their arrival.
    """

    def __init__(self, server: Any) -> None:
        super().__init__(
            server, server.trace_packet, server.trace_pdu, server.trace_connect
        )
        # The last unfinished request for each Unit ID.
        self.unfinished: dict[int, asyncio.Task] = {}

    def callback_data(self, data: bytes, addr: tuple | None = None) -> int:
        """Start every complete request in the data; pymodbus would lose all but one."""
        used = 0
        while used < len(data):
            rest = data[used:]
            request: ModbusPDU | None
            try:
                # The method of the direct base class would also answer the request.
                length = TransactionManager.callback_data(self, rest, addr)
                request = self.last_pdu
            except ModbusIOException:
                length, unit_id, transaction, frame = self.framer.decode(rest)
                request = UnreadableRequest(frame[0], unit_id, transaction)
            used += length
            if request is None:
                break
            self.start(request, addr)
            if self.is_closing:
                return len(data)
        return used

    def start(self, request: ModbusPDU, addr: tuple | None) -> None:
        device = self.server.context.devices.get(request.dev_id)
        fault = device.faults.take(request.function_code) if device else None
        if fault and fault.kind == "disconnect":
            self.close()
            return
        delay = None
        if fault and fault.kind == "delay":
            delay = self.loop.time() + fault.seconds, device.faults.replaced
        unit_id = request.dev_id
        task = self.loop.create_task(
            self.finish(request, addr, fault, delay, self.unfinished.get(unit_id))
        )
        self.unfinished[unit_id] = task

        def finished(task: asyncio.Task) -> None:
            if self.unfinished.get(unit_id) is task:
                del self.unfinished[unit_id]

        task.add_done_callback(finished)

    async def finish(
        self,
        request: ModbusPDU,
        addr: tuple | None,
        fault: Fault | None,
        delay: tuple[float, asyncio.Event] | None,
        previous: asyncio.Task | None,
    ) -> None:
        """Answer a request; a client that left does not stop a delayed write."""
        if previous:
            await asyncio.wait([previous])
        if delay:
            until, replaced = delay
            with suppress(asyncio.TimeoutError):
                await asyncio.wait_for(replaced.wait(), until - self.loop.time())
        if fault and fault.kind == "no-response":
            return
        if fault and fault.kind == "exception":
            answer = ExceptionResponse(
                request.function_code,
                fault.code,
                device_id=request.dev_id,
                transaction=request.transaction_id,
            )
            self.server_send(answer, addr)
            return
        await self.answer(request, addr)

    async def answer(self, request: ModbusPDU, addr: tuple | None) -> None:
        """Answer from the data store.

        This does not call pymodbus's own handle_request, whose parameters differ
        between 3.16 releases.
        """
        context = self.server.context
        try:
            if self.server.broadcast_enable and not request.dev_id:
                for unit_id in context.device_ids():
                    await request.datastore_update(context, unit_id)
                return
            answer = await request.datastore_update(context, request.dev_id)
        except NoSuchIdException:
            if self.server.ignore_missing_devices:
                return
            LOG.error("No device with Unit ID %s", request.dev_id)
            answer = ExceptionResponse(
                request.function_code, ExcCodes.GATEWAY_NO_RESPONSE
            )
        except Exception:
            LOG.exception("The data store failed")
            answer = ExceptionResponse(request.function_code, ExcCodes.DEVICE_FAILURE)
        answer.transaction_id = request.transaction_id
        answer.dev_id = request.dev_id
        self.server_send(answer, addr)

    def server_send(self, pdu: Any, addr: tuple | None) -> None:
        if self.transport:
            super().server_send(pdu, addr)

    def send(self, data: bytes, addr: tuple | None = None) -> None:
        """Keep the part of a next request that came before a late answer."""
        received = self.recv_buffer
        super().send(data, addr)
        if self.comm_params.comm_type == CommType.TCP:
            self.recv_buffer = received


def serve_devices(server: Any, context: Any) -> None:
    """Let a pymodbus server answer from these devices, with their faults."""
    server.context = context
    server.callback_new_connection = lambda: RequestHandler(server)
