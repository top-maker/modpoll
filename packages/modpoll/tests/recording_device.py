"""A Modbus TCP device for tests that records every read it gets."""

from contextlib import contextmanager
import socketserver
import struct
import threading


@contextmanager
def recording_device(*, refuse=(), ignore=(), fill=0):
    """Serve ``fill`` bytes on a free port; yield (port, requests).

    ``requests`` collects (function code, address, quantity). A read that starts at an
    address in ``refuse`` gets exception 02, one in ``ignore`` gets no response.
    """
    requests = []

    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            stream = self.request.makefile("rb")
            while len(frame := stream.read(12)) == 12:
                transaction, _, _, unit, function, address, quantity = struct.unpack(
                    ">HHHBBHH", frame
                )
                requests.append((function, address, quantity))
                if address in ignore:
                    continue
                if address in refuse:
                    pdu = bytes([function | 0x80, 2])
                else:
                    size = (quantity + 7) // 8 if function < 3 else quantity * 2
                    pdu = bytes([function, size]) + bytes([fill]) * size
                self.request.sendall(
                    struct.pack(">HHHB", transaction, 0, len(pdu) + 1, unit) + pdu
                )

    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler) as server:
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield server.server_address[1], requests
        finally:
            server.shutdown()
