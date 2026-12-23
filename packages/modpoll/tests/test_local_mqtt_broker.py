"""Opt-in MQTT integration against a disposable local Mosquitto container.

Run with MODPOLL_MQTT_INTEGRATION=1 and Docker access. The container publishes
only on loopback, uses a temporary password file, and is removed at teardown.
"""

from contextlib import contextmanager
import json
import os
import queue
import signal
import socket
import subprocess
import sys
import time

import pytest
from paho.mqtt.client import CallbackAPIVersion, Client, MQTTProtocolVersion
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.properties import Properties

from modpoll.main import process_mqtt_command
from modpoll.mqtt_task import MqttHandler

from .recording_device import recording_device

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.environ.get("MODPOLL_MQTT_INTEGRATION") != "1",
        reason="requires local Docker broker",
    ),
]
IMAGE = "eclipse-mosquitto:2"


def docker(*args):
    return subprocess.run(
        ["docker", *args], check=True, text=True, capture_output=True
    ).stdout.strip()


def wait_for(predicate, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(0.05)
    raise AssertionError("Timed out waiting for broker state")


@pytest.fixture
def broker(tmp_path):
    tmp_path.chmod(0o755)
    password_dir = tmp_path / "broker"
    password_dir.mkdir(mode=0o777)
    password_dir.chmod(0o777)
    docker(
        "run",
        "--rm",
        "--user",
        f"{os.getuid()}:{os.getgid()}",
        "-v",
        f"{password_dir}:/work",
        "--entrypoint",
        "mosquitto_passwd",
        IMAGE,
        "-b",
        "-c",
        "/work/passwords",
        "tester",
        "secret",
    )
    (password_dir / "passwords").chmod(0o644)
    (password_dir / "mosquitto.conf").write_text(
        "listener 1883 0.0.0.0\nallow_anonymous false\npassword_file /mosquitto/config/passwords\npersistence false\n"
    )
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    container = docker(
        "run",
        "-d",
        "-p",
        f"127.0.0.1:{port}:1883",
        "-v",
        f"{password_dir}:/mosquitto/config:ro",
        IMAGE,
    )
    try:
        endpoint = docker("port", container, "1883/tcp")
        port = int(endpoint.rsplit(":", 1)[1])
        yield container, port
    finally:
        subprocess.run(["docker", "rm", "-f", container], capture_output=True)


def handler(port, version="3.1.1", password="secret"):
    result = MqttHandler(
        "test",
        "127.0.0.1",
        port,
        "tester",
        password,
        None,
        0,
        subscribe_topics=["modpoll/+/set"],
        mqtt_version=version,
        allow_write=True,
    )
    assert result.setup()
    return result


def publisher(port, version):
    protocol = (
        MQTTProtocolVersion.MQTTv5 if version == "5.0" else MQTTProtocolVersion.MQTTv311
    )
    client = Client(CallbackAPIVersion.VERSION2, protocol=protocol)
    client.username_pw_set("tester", "secret")
    client.connect("127.0.0.1", port)
    client.loop_start()
    wait_for(client.is_connected)
    return client


def receive(handler):
    value = handler.receive()
    return value if value[0] else None


@pytest.mark.parametrize("version", ["3.1.1", "5.0"])
def test_retained_command_is_rejected_and_reconnect_restores_subscription(
    broker, version
):
    container, port = broker
    pub = publisher(port, version)
    poller = handler(port, version)
    try:
        pub.publish(
            "modpoll/meter/set",
            '{"object_type":"coil","address":1,"value":1}',
            retain=True,
        ).wait_for_publish()
        assert poller.connect()
        topic, payload, retained = wait_for(lambda: receive(poller))
        assert retained is True
        assert (
            process_mqtt_command(topic, payload, retained, "modpoll/+/set", []) is False
        )
        pub.publish("modpoll/meter/set", b"", retain=True).wait_for_publish()
        # Discard the live deletion notification before the reconnect check.
        assert wait_for(lambda: receive(poller)) == ("modpoll/meter/set", b"", False)
        docker("stop", "--time", "0", container)
        wait_for(lambda: not poller.is_connected())
        wait_for(lambda: not pub.is_connected())
        docker("start", container)
        wait_for(poller.is_connected, timeout=25)
        # Publisher also uses Paho automatic reconnection.
        wait_for(pub.is_connected, timeout=25)
        time.sleep(0.2)
        pub.publish("modpoll/meter/set", b"after-reconnect").wait_for_publish()
        assert wait_for(lambda: receive(poller)) == (
            "modpoll/meter/set",
            b"after-reconnect",
            False,
        )
    finally:
        poller.close()
        pub.disconnect()
        pub.loop_stop()


def test_authentication_rejection_and_queue_full(broker, caplog):
    _, port = broker
    rejected = handler(port, password="wrong")
    try:
        assert rejected.connect() is False
        assert not rejected.is_connected()
    finally:
        rejected.close()
    bounded = handler(port)
    bounded.rx_queue = queue.Queue(maxsize=1)
    message = type(
        "Message", (), {"topic": "modpoll/meter/set", "payload": b"{}", "retain": 0}
    )()
    bounded._on_message(None, None, message)
    bounded._on_message(None, None, message)
    assert bounded.rx_queue.qsize() == 1
    assert "queue is full" in caplog.text


TOPIC = "site/meter/command"
CONFIG = """device,meter,1,,
poll,holding_register,10,4,BE_BE
ref,target,10,uint16,rw
ref,wide,11,uint32,rw
ref,fixed,13,uint16,r
"""


def command(address, value):
    return json.dumps(
        {"object_type": "holding_register", "address": address, "value": value}
    )


def writes(requests):
    return [request for request in requests if request[0] in (5, 6, 15, 16)]


@contextmanager
def session(port, version, clientid="fixed"):
    """Connect as modpoll's client ID, and leave a session that the broker keeps."""
    five = version == "5.0"
    client = Client(
        CallbackAPIVersion.VERSION2,
        client_id=clientid,
        protocol=MQTTProtocolVersion.MQTTv5 if five else MQTTProtocolVersion.MQTTv311,
        clean_session=None if five else False,
    )
    client.username_pw_set("tester", "secret")
    received, present, subscribed = [], [], []
    client.on_connect = lambda c, u, flags, rc, p: present.append(flags.session_present)
    client.on_message = lambda c, u, message: received.append(message.payload)
    client.on_subscribe = lambda *args: subscribed.append(True)
    options = {}
    if five:
        # Without an expiry interval an MQTT 5.0 session ends with its connection.
        options["properties"] = Properties(PacketTypes.CONNECT)
        options["properties"].SessionExpiryInterval = 3600
        options["clean_start"] = False
    client.connect("127.0.0.1", port, **options)
    client.loop_start()
    try:
        wait_for(lambda: present)
        yield client, received, present[0], subscribed
    finally:
        client.disconnect()
        client.loop_stop()


def keep_subscription(port, version):
    with session(port, version) as (client, _, _, subscribed):
        client.subscribe("site/+/command", 1)
        wait_for(lambda: subscribed)


@contextmanager
def running(tmp_path, broker_port, device_port, version, *options):
    """Run modpoll with a fixed client ID and QoS 1; yield a function that reads its log."""
    config = tmp_path / "meter.csv"
    config.write_text(CONFIG)
    log = tmp_path / "modpoll.log"
    with log.open("w") as stream:
        process = subprocess.Popen(
            [sys.executable, "-m", "modpoll", "--daemon", "--config", str(config)]
            + ["--tcp", "127.0.0.1", "--tcp-port", str(device_port)]
            + ["--rate", "0.2", "--interval", "0", "--loglevel", "DEBUG"]
            + ["--mqtt-host", "127.0.0.1", "--mqtt-port", str(broker_port)]
            + ["--mqtt-user", "tester", "--mqtt-pass", "secret"]
            + ["--mqtt-version", version, "--mqtt-qos", "1"]
            + ["--mqtt-clientid", "fixed"]
            + ["--mqtt-subscribe-topic-pattern", "site/+/command", *options],
            stdout=subprocess.DEVNULL,
            stderr=stream,
        )
    try:
        yield log.read_text
    finally:
        process.send_signal(signal.SIGTERM)
        assert process.wait(timeout=20) == 0


def polled_again(requests):
    count = len(requests)
    wait_for(lambda: len(requests) > count + 2)


@pytest.mark.parametrize("version", ["3.1.1", "5.0"])
def test_without_allow_write_queued_and_new_commands_do_not_reach_the_device(
    broker, tmp_path, version
):
    _, port = broker
    keep_subscription(port, version)
    pub = publisher(port, version)
    try:
        for value in (4321, 4322):
            pub.publish(TOPIC, command(10, value), qos=1).wait_for_publish()
        with recording_device() as (device_port, requests):
            with running(tmp_path, port, device_port, version) as log:
                wait_for(lambda: "Received UNSUBACK" in log())
                polled_again(requests)
                discarded = log().count("Discarded an MQTT message")
                assert discarded == 2, "the broker must deliver both queued commands"
                pub.publish(TOPIC, command(10, 4323), qos=1).wait_for_publish()
                polled_again(requests)
                assert log().count("Discarded an MQTT message") == discarded
                text = log()
            assert writes(requests) == []
        first, second = [
            line for line in text.splitlines() if "Discarded an MQTT message" in line
        ]
        assert "| W |" in first and "--allow-write" in first
        assert "| D |" in second
    finally:
        pub.disconnect()
        pub.loop_stop()


@pytest.mark.parametrize("version", ["3.1.1", "5.0"])
def test_writing_works_again_after_a_run_without_writing(broker, tmp_path, version):
    _, port = broker
    pub = publisher(port, version)

    def keep_session():
        # modpoll itself keeps an MQTT 3.1.1 session, but not an MQTT 5.0 one.
        if version == "5.0":
            with session(port, version):
                pass

    try:
        with recording_device() as (device_port, requests):
            with running(tmp_path, port, device_port, version, "--allow-write") as log:
                wait_for(lambda: "Subscribed successfully" in log())
                pub.publish(TOPIC, command(10, 1), qos=1).wait_for_publish()
                wait_for(lambda: writes(requests) == [(6, 10, 1)])
            if version == "5.0":
                keep_subscription(port, version)
            requests.clear()
            pub.publish(TOPIC, command(10, 2), qos=1).wait_for_publish()
            with running(tmp_path, port, device_port, version) as log:
                wait_for(lambda: "Received UNSUBACK" in log())
                polled_again(requests)
                assert "session present" in log()
                assert "Discarded an MQTT message" in log()
            assert writes(requests) == []

            if version == "3.1.1":
                pub.publish(TOPIC, command(10, 3), qos=1).wait_for_publish()
                with session(port, version) as (_, received, present, _):
                    time.sleep(0.5)
                    assert present and received == []
            keep_session()
            with running(tmp_path, port, device_port, version, "--allow-write") as log:
                wait_for(lambda: "Subscribed successfully" in log())
                assert "session present" in log()
                for address, value in ((13, 9), (11, 9), (12, [9, 9]), (11, [4, 5])):
                    pub.publish(TOPIC, command(address, value), qos=1)
                pub.publish(TOPIC, command(10, 6), qos=1).wait_for_publish()
                wait_for(lambda: (6, 10, 6) in requests)
                assert log().count("Refused an MQTT write command") == 3
            assert writes(requests) == [(16, 11, 2), (6, 10, 6)]
    finally:
        pub.disconnect()
        pub.loop_stop()
