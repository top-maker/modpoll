"""Adapt validated WoT configuration to the existing Modpoll execution engine."""

from modpoll_wot import AcquisitionError
from modpoll_wot import MAX_BYTES, PROFILE_VERSION, loads_model
import requests

from .login import headers


def read_payload(location, *, timeout):
    """The exact bytes of a configuration, from a file or an http(s) URL, at most 1 MiB."""
    if location.startswith(("http://", "https://")):
        with requests.get(
            location, headers=headers(), timeout=timeout, stream=True
        ) as response:
            response.raise_for_status()
            chunks, size = [], 0
            for chunk in response.iter_content(65536):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise ValueError(f"{location}: configuration exceeds 1 MiB")
                chunks.append(chunk)
        return b"".join(chunks)
    try:
        with open(location, "rb") as stream:
            payload = stream.read(MAX_BYTES + 1)
    except OSError as exc:
        raise AcquisitionError(f"{location}: {exc}") from exc
    if len(payload) > MAX_BYTES:
        raise AcquisitionError(f"{location}: configuration exceeds 1 MiB")
    return payload


def read_model(
    location, *, timeout, unit_id, host=None, port=None, parameters=None, payload=None
):
    """Load a model; ``payload`` are its bytes when the caller already has them."""
    instance = {"host": host, "port": port, "parameters": parameters}
    if payload is None:
        payload = read_payload(location, timeout=timeout)
    model = loads_model(payload, source=location, unit_id=unit_id, **instance)
    # Enforce application policy even with an older, exactly pinned wheel.
    if model.profile_version != PROFILE_VERSION:
        raise ValueError(
            "unsupported executable profile; "
            f"expected modpoll:version '{PROFILE_VERSION}'"
        )
    return model


def create_devices(model):
    # The shared interpreter has no dependency on the application or PyModbus.
    from .modbus_task import Device, Poller, Point

    device = Device(model.title, model.unit_id)
    function_codes = {
        "coil": 1,
        "discrete_input": 2,
        "holding_register": 3,
        "input_register": 4,
    }
    for group in model.groups:
        poller = Poller(
            device,
            function_codes[group.table],
            group.start,
            group.quantity,
            group.byte_order,
        )
        for member in group.members:
            address = str(group.start + member.offset)
            if member.bit is not None:
                address += ":" + str(member.bit)
            access = ("r" if member.readable else "") + ("w" if member.writable else "")
            point = Point(
                device,
                member.property,
                address,
                member.data_type,
                access,
                member.unit,
                member.multiplier,
            )
            point.endian = member.byte_order
            point.physical_bits = member.physical_bits
            point.bit_count = member.bit_count
            point.scalar = member.scalar
            if member.readable:
                poller.add_readable_point(point)
            device.add_point_mapping(point)
        device.pollerList.append(poller)
    return [device]
