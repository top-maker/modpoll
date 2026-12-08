import socket
import subprocess
import sys

import pytest

from ports import PortTaken, accepts, on_free_port, wait_until_serving


@pytest.mark.integration
def test_a_port_taken_before_modsim_binds_is_retried_on_another_port(tmp_path):
    with socket.socket() as squatter:
        # Bound but not listening, like a client's ephemeral source port.
        squatter.bind(("127.0.0.1", 0))
        taken = squatter.getsockname()[1]
        # The first attempt loses the race: another socket holds the port.
        candidates = iter([taken])
        started = []

        def start(port):
            port = next(candidates, port)
            log = (tmp_path / f"modsim-{len(started)}.log").open("w+")
            process = subprocess.Popen(
                [sys.executable, "-m", "modsim", "--port", str(port), "--log", "error"],
                stdout=log,
                stderr=log,
            )
            started.append((process, log))
            wait_until_serving(process, log, port)
            return port

        try:
            port = on_free_port(start)
            assert port != taken
            assert accepts(port)
            assert len(started) == 2
            assert started[0][0].returncode != 0
        finally:
            for process, log in started:
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=5)
                log.close()


def test_a_port_taken_on_every_attempt_fails_the_test():
    attempts = []

    def start(port):
        attempts.append(port)
        raise PortTaken(f"port {port} taken")

    with pytest.raises(pytest.fail.Exception, match="3 attempts"):
        on_free_port(start, attempts=3)
    assert len(attempts) == 3
