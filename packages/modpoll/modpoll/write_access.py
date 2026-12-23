"""Decide whether a write command stays inside the points declared writable."""

from .modbus_task import Device, Point

_FUNCTION_CODES = {"coil": 1, "holding_register": 3}
_DECLARE = (
    "To allow it, declare a point there writable: rw in the fifth column of a CSV "
    "configuration, or no readOnly in a Thing Model"
)


def writable_points(device: Device, table=None):
    """The points of ``device`` that a command may write, in one table or in both."""
    codes = _FUNCTION_CODES.values() if table is None else (_FUNCTION_CODES[table],)
    return [
        point
        for point in device.points.values()
        if "w" in point.rw and point.poller is not None and point.poller.fc in codes
    ]


def write_refusal(device: Device, table: str, address: int, count: int = 1):
    """Return why ``count`` coils or registers from ``address`` may not be written, or None.

    ``table`` is ``coil`` or ``holding_register``. The addresses are the physical ones of
    the command, so points are compared by the coils and register bits that they cover.
    """
    declared: dict[int, int] = {}
    points = writable_points(device, table)
    for point in points:
        for cell, mask in _cells(point).items():
            declared[cell] = declared.get(cell, 0) | mask
    noun = table.replace("_", " ")
    span = range(address, address + count)
    for cell in span:
        if not declared.get(cell):
            return f"{noun} {cell} is not part of a writable point. {_DECLARE}"
    if table == "coil":
        return None
    for cell in span:
        if declared[cell] != 0xFFFF:
            return (
                f"only some bits of {noun} {cell} are declared writable, and a command "
                "writes the whole register. To allow it, declare a writable point that "
                "covers the whole register"
            )
    for point in points:
        cells = _cells(point)
        if any(cell in cells for cell in span) and not all(
            cell in span for cell in cells
        ):
            return (
                f"it writes only a part of the writable point {point.name}. Write "
                f"{noun}s {min(cells)}-{max(cells)} in one command"
            )
    return None


def _cells(point: Point) -> dict[int, int]:
    """Map each physical coil or register of a point to the bits that the point covers."""
    poller = point.poller
    if poller.fc == 1:
        if point.physical_bits:
            start, count = point.address, point.bit_count
        else:
            # A CSV address counts groups of eight coils from the start of the poll block.
            start = poller.start_address + (point.address - poller.start_address) * 8
            count = point.bit_group_width * 8
        end = min(start + count, poller.start_address + poller.size)
        return dict.fromkeys(range(start, end), 1)
    if point.bit is not None:
        endian = getattr(point, "endian", None) or poller.endian
        swapped = endian.upper().startswith("LE_")
        return {point.address: 1 << (point.bit ^ 8 if swapped else point.bit)}
    if point.dtype in ("bool", "bool8"):
        # These read the first byte of the register only.
        return {point.address: 0xFF00}
    if point.dtype == "bool16":
        # Sixteen bits are one register, although the loader reserves two.
        return {point.address: 0xFFFF}
    return dict.fromkeys(
        range(point.address, point.address + point.point_width), 0xFFFF
    )
