import os
import queue
import ssl
import time

import pytest
from modpoll.mqtt_task import MqttHandler


def test_mqtt_task_setup():
    mqtt_handler = MqttHandler(
        name="test_mqtt",
        host="broker.emqx.io",
        port=1883,
        user=None,
        password=None,
        clientid="test_client_13579",
        qos=0,
        subscribe_topics=["test/topic"],
    )

    assert mqtt_handler.setup()

    # Test MQTT client properties
    assert mqtt_handler.mqtt_client is not None
    assert mqtt_handler.host == "broker.emqx.io"
    assert mqtt_handler.port == 1883

    # Clean up
    mqtt_handler.close()


def test_receive_empty_queue_returns_none():
    handler = MqttHandler(
        name="test_mqtt",
        host="broker.emqx.io",
        port=1883,
        user=None,
        password=None,
        clientid="test_client_13579",
        qos=0,
    )

    topic, payload, retained = handler.receive()

    assert topic is None
    assert payload is None
    assert retained is False


def test_receive_returns_message_when_available():
    handler = MqttHandler(
        name="test_mqtt",
        host="broker.emqx.io",
        port=1883,
        user=None,
        password=None,
        clientid="test_client_13579",
        qos=0,
    )

    class FakeQueue:
        def get(self, block=False):
            return ("some/topic", b"payload", True)

    handler.rx_queue = FakeQueue()

    topic, payload, retained = handler.receive()

    assert topic == "some/topic"
    assert payload == b"payload"
    assert retained is True


def test_message_callback_preserves_retained_flag():
    handler = MqttHandler(
        name="test_mqtt",
        host="broker.local",
        port=1883,
        user=None,
        password=None,
        clientid="test_client",
        qos=0,
        allow_write=True,
    )

    class Message:
        topic = "modpoll/meter/set"
        payload = b"{}"
        retain = 1

    handler.rx_queue = queue.Queue(maxsize=1000)
    handler._on_message(None, None, Message())
    assert handler.receive() == ("modpoll/meter/set", b"{}", True)


def test_message_is_immediately_available_on_default_queue():
    handler = MqttHandler(
        "test", "localhost", 1883, None, None, None, 0, allow_write=True
    )
    message = type("Message", (), {"topic": "a", "payload": b"x", "retain": 0})()
    handler._on_message(None, None, message)
    assert handler.receive() == ("a", b"x", False)


def test_publish_when_connected_calls_client_publish():
    handler = MqttHandler(
        name="test_mqtt",
        host="broker.emqx.io",
        port=1883,
        user=None,
        password=None,
        clientid="test_client_13579",
        qos=1,
    )

    class StubClient:
        def __init__(self):
            self.calls = []

        def is_connected(self):
            return True

        def publish(self, topic, msg, qos, retain):
            self.calls.append((topic, msg, qos, retain))

            class PubInfo:
                rc = 0

            return PubInfo()

    stub = StubClient()
    handler.mqtt_client = stub

    result = handler.publish("topic", "message", qos=2, retain=True)

    assert result.rc == 0
    assert stub.calls == [("topic", "message", 2, True)]


def test_setup_respects_tls_option(monkeypatch):
    called = {}
    handler = MqttHandler(
        name="test_mqtt",
        host="broker.emqx.io",
        port=8883,
        user=None,
        password=None,
        clientid="client",
        qos=0,
        subscribe_topics=["secure/topic"],
        use_tls=True,
        tls_version="tlsv1.2",
        mqtt_version="3.1.1",
    )

    def fake_setup_tls():
        called["tls"] = True

    monkeypatch.setattr(handler, "_setup_tls", fake_setup_tls)

    assert handler.setup()
    assert called.get("tls") is True
    assert handler.mqtt_client is not None


def test_publish_skips_when_disconnected_qos0(monkeypatch):
    handler = MqttHandler(
        name="test_mqtt",
        host="broker.emqx.io",
        port=1883,
        user=None,
        password=None,
        clientid="test_client_13579",
        qos=0,
    )

    class StubClient:
        def is_connected(self):
            return False

    handler.mqtt_client = StubClient()

    result = handler.publish("topic", "msg")

    assert result is None


def test_connect_mqtt_v311_omits_clean_session_kwarg(monkeypatch):
    """paho-mqtt 2.x rejects clean_session in connect(); it is set on the Client constructor."""
    handler = MqttHandler(
        name="test_mqtt",
        host="broker.local",
        port=1883,
        user=None,
        password=None,
        clientid="test_client",
        qos=0,
        mqtt_version="3.1.1",
    )

    assert handler.setup()

    captured = {}

    def fake_connect(**kwargs):
        captured.update(kwargs)
        return 0

    monkeypatch.setattr(handler.mqtt_client, "connect", fake_connect)

    class Flags:
        session_present = False

    def fake_loop_start():
        handler._on_connect(handler.mqtt_client, None, Flags(), 0, None)

    monkeypatch.setattr(handler.mqtt_client, "loop_start", fake_loop_start)

    assert handler.connect() is True
    assert "clean_session" not in captured
    assert captured == {
        "host": "broker.local",
        "port": 1883,
        "keepalive": 60,
    }


def test_publish_attempts_reconnect_when_disconnected_qos1(monkeypatch):
    handler = MqttHandler(
        name="test_mqtt",
        host="broker.emqx.io",
        port=1883,
        user=None,
        password=None,
        clientid="test_client_13579",
        qos=1,
    )

    class StubClient:
        def is_connected(self):
            return False

    handler.mqtt_client = StubClient()

    called = {}

    def fake_connect():
        called["connect"] = True
        return False

    monkeypatch.setattr(handler, "connect", fake_connect)

    result = handler.publish("topic", "msg")

    assert result is None
    assert called.get("connect") is True


@pytest.mark.integration
@pytest.mark.skipif(
    not os.environ.get("MODPOLL_PUBLIC_NETWORK")
    and not os.environ.get("MODPOLL_MQTT_HOST"),
    reason="connects to a public broker; set MODPOLL_PUBLIC_NETWORK=1 or MODPOLL_MQTT_HOST",
)
def test_mqtt_task_connect():
    import os
    import uuid

    mqtt_handler = MqttHandler(
        name="test_mqtt",
        host=os.environ.get("MODPOLL_MQTT_HOST", "broker.emqx.io"),
        port=int(os.environ.get("MODPOLL_MQTT_PORT", "1883")),
        user=None,
        password=None,
        clientid="modpoll-test-" + uuid.uuid4().hex,
        qos=0,
    )

    assert mqtt_handler.setup()
    assert mqtt_handler.connect()

    # Add a short delay to allow the connection to establish
    time.sleep(1)

    # Test connection
    assert mqtt_handler.is_connected()

    # Clean up
    mqtt_handler.close()


def test_connect_waits_for_connack_and_reports_rejection(monkeypatch):
    handler = MqttHandler(
        name="test_mqtt",
        host="broker.local",
        port=1883,
        user=None,
        password=None,
        clientid="test_client",
        qos=0,
    )
    assert handler.setup()

    class StubClient:
        def connect(self, **kwargs):
            return 0

        def loop_start(self):
            handler._on_connect(
                self, None, type("Flags", (), {"session_present": False})(), 5, None
            )

        def loop_stop(self):
            pass

        def is_connected(self):
            return False

    handler.mqtt_client = StubClient()
    assert handler.connect() is False
    assert not handler.is_connected()


def test_connect_reports_success_after_connack():
    handler = MqttHandler(
        name="test_mqtt",
        host="broker.local",
        port=1883,
        user=None,
        password=None,
        clientid="test_client",
        qos=0,
    )
    assert handler.setup()

    class StubClient:
        def connect(self, **kwargs):
            return 0

        def loop_start(self):
            handler._on_connect(
                self, None, type("Flags", (), {"session_present": False})(), 0, None
            )

        def is_connected(self):
            return True

    handler.mqtt_client = StubClient()
    assert handler.connect() is True
    assert handler.is_connected()


def test_received_payload_is_never_logged(caplog):
    import logging

    handler = MqttHandler(
        "t", "broker.local", 1883, None, None, "c", 0, allow_write=True
    )
    message = type(
        "M", (), {"retain": 0, "topic": "a/b", "payload": b"\x00\xffsecret"}
    )()
    with caplog.at_level(logging.DEBUG):
        handler._on_message(None, None, message)
    info = [r.getMessage() for r in caplog.records if r.levelno == logging.INFO]
    assert any("a/b" in line for line in info)
    assert "secret" not in caplog.text


@pytest.mark.parametrize("session_present", [False, True])
@pytest.mark.parametrize("allow_write", [False, True])
def test_every_connection_sets_the_subscription(allow_write, session_present):
    calls = []

    class Client:
        def subscribe(self, topic, qos):
            calls.append(("subscribe", topic, qos))

        def unsubscribe(self, topic):
            calls.append(("unsubscribe", topic))

    handler = MqttHandler(
        *("t", "broker.local", 1883, None, None, "c", 1),
        subscribe_topics=["site/+/command"],
        allow_write=allow_write,
    )
    flags = type("Flags", (), {"session_present": session_present})()
    expected = (
        ("subscribe", "site/+/command", 1)
        if allow_write
        else ("unsubscribe", "site/+/command")
    )
    for _ in range(2):
        handler._on_connect(Client(), None, flags, 0, None)
    assert calls == [expected, expected]
    handler._on_connect(Client(), None, flags, 5, None)
    assert len(calls) == 2


def test_without_writing_messages_are_dropped_and_one_warning_is_logged(caplog):
    import logging

    handler = MqttHandler("t", "broker.local", 1883, None, None, "c", 0)
    message = type("M", (), {"retain": 0, "topic": "a/b", "payload": b"secret"})()
    with caplog.at_level(logging.DEBUG):
        for _ in range(3):
            handler._on_message(None, None, message)
    assert handler.receive() == (None, None, False)
    assert [record.levelno for record in caplog.records] == [
        logging.WARNING,
        logging.DEBUG,
        logging.DEBUG,
    ]
    assert "--allow-write" in caplog.records[0].getMessage()
    assert "secret" not in caplog.text


class TlsClient:
    def __init__(self, error=None):
        self.error, self.calls = error, []

    def tls_set(self, **kwargs):
        if self.error:
            raise self.error
        self.calls.append(kwargs)


def tls_handler(client, **options):
    handler = MqttHandler(
        "t", "broker.local", 8883, None, None, "c", 0, use_tls=True, **options
    )
    handler.mqtt_client = client
    return handler


@pytest.mark.parametrize(
    "version, expected",
    [
        ("tlsv1.2", "PROTOCOL_TLSv1_2"),
        ("TLSv1.1", "PROTOCOL_TLSv1_1"),
        ("tlsv1", "PROTOCOL_TLSv1"),
        ("other", "PROTOCOL_TLS"),
    ],
)
def test_tls_version_names_map_to_ssl_protocols(version, expected):
    client = TlsClient()
    tls_handler(client, tls_version=version, cacerts="ca.pem")._setup_tls()
    (call,) = client.calls
    assert call["tls_version"] == getattr(ssl, expected)
    assert call["ca_certs"] == "ca.pem"


@pytest.mark.parametrize(
    "insecure, expected", [(False, "CERT_REQUIRED"), (True, "CERT_NONE")]
)
def test_insecure_flag_decides_certificate_verification(insecure, expected):
    client = TlsClient()
    tls_handler(client, tls_version="tlsv1.2", insecure=insecure)._setup_tls()
    assert client.calls[0]["cert_reqs"] == getattr(ssl, expected)


@pytest.mark.parametrize("error", [ssl.SSLError("bad"), OSError("no ca file")])
def test_tls_setup_errors_are_logged_and_raised(error, caplog):
    handler = tls_handler(TlsClient(error), tls_version="tlsv1.2")
    with pytest.raises(type(error)):
        handler._setup_tls()
    assert "setup error" in caplog.text.lower()
