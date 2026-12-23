import json

import pytest

from modpoll import main
from modpoll.config_loader import load_devices
from modpoll.main import process_mqtt_command


def make_device(name, access="rw"):
    text = (
        f"device,{name},1,,\npoll,holding_register,10,4,BE_BE\n"
        f"ref,one,10,uint16,{access}\nref,two,11,uint16,{access}\n"
        f"poll,coil,0,8,BE_BE\nref,coils,0,bool,{access}\n"
    )
    (device,), _ = load_devices("meter.csv", payload=text.encode(), timeout=1)
    return device


class FakeHandler:
    def __init__(self, devices):
        self.devices = devices
        self.writes = []

    def get_device_list(self):
        return self.devices

    def write_coil(self, *args):
        self.writes.append(("coil", args))
        return True

    def write_register(self, *args):
        self.writes.append(("holding_register", args))
        return True


def test_valid_register_command_routes_one_topic_level():
    handler = FakeHandler([make_device("meter.+")])

    assert process_mqtt_command(
        "modpoll/meter.+/set",
        json.dumps({"object_type": "holding_register", "address": 10, "value": 7}),
        False,
        "modpoll/+/set",
        [handler],
    )
    assert handler.writes == [("holding_register", ("meter.+", 10, 7))]


def test_malformed_retained_and_ambiguous_commands_do_not_write():
    device = make_device("meter")
    one = FakeHandler([device])
    two = FakeHandler([device])
    pattern = "modpoll/+/set"
    valid = json.dumps({"object_type": "coil", "address": 1, "value": True})

    for payload, retained, handlers in [
        (b"[1,2]", False, [one]),
        (b"\xff", False, [one]),
        (b"[" * 65536, False, [one]),
        (valid.ljust(65537).encode(), False, [one]),
        (valid, True, [one]),
        (valid, False, [one, two]),
        (valid, False, [FakeHandler([device, device])]),
    ]:
        assert not process_mqtt_command(
            "modpoll/meter/set", payload, retained, pattern, handlers
        )
    assert one.writes == []
    assert two.writes == []


def test_invalid_write_fields_do_not_reach_handler():
    handler = FakeHandler([make_device("meter")])
    for value in [-1, 65536, True, 7.0, "7"]:
        payload = json.dumps(
            {"object_type": "holding_register", "address": 10, "value": value}
        )
        assert not process_mqtt_command(
            "modpoll/meter/set", payload, False, "modpoll/+/set", [handler]
        )
    assert not process_mqtt_command(
        "modpoll/meter/set",
        json.dumps({"object_type": "holding_register", "address": 65536, "value": 7}),
        False,
        "modpoll/+/set",
        [handler],
    )
    assert handler.writes == []


def test_documented_multiple_register_mqtt_command_is_accepted():
    handler = FakeHandler([make_device("meter")])
    payload = json.dumps(
        {"object_type": "holding_register", "address": 10, "value": [1, 2]}
    )

    assert process_mqtt_command(
        "modpoll/meter/set", payload, False, "modpoll/+/set", [handler]
    )
    assert handler.writes == [("holding_register", ("meter", 10, [1, 2]))]


@pytest.mark.parametrize(
    "table, address, value, place",
    [
        ("holding_register", 10, 54321, "address=10:"),
        ("holding_register", 12, [54321, 54322], "address=12-13:"),
        ("coil", 9, 1, "address=9:"),
    ],
)
def test_a_refusal_names_the_place_and_reason_but_not_the_value(
    caplog, table, address, value, place
):
    handler = FakeHandler([make_device("meter", "r")])
    payload = json.dumps({"object_type": table, "address": address, "value": value})
    with caplog.at_level("DEBUG"):
        assert not process_mqtt_command(
            "modpoll/meter/set", payload, False, "modpoll/+/set", [handler]
        )
    assert handler.writes == []
    (record,) = caplog.records
    message = record.getMessage()
    assert record.levelname == "WARNING"
    for part in ("device=meter", f"table={table}", place, "not part of a writable"):
        assert part in message
    assert "rw in the fifth column" in message
    assert "5432" not in message


def test_only_the_named_device_decides():
    """Another device with the same points, also with the same Unit ID, permits nothing."""
    handlers = [
        FakeHandler([make_device("meter", "r"), make_device("open")]),
        FakeHandler([make_device("third", "r")]),
    ]
    payload = json.dumps({"object_type": "coil", "address": 3, "value": 1})
    results = [
        process_mqtt_command(
            f"modpoll/{name}/set", payload, False, "modpoll/+/set", handlers
        )
        for name in ("meter", "third", "open")
    ]
    assert results == [False, False, True]
    assert handlers[0].writes == [("coil", ("open", 3, 1))]
    assert handlers[1].writes == []


def test_a_failed_write_does_not_log_the_value(caplog):
    handler = FakeHandler([make_device("meter")])
    handler.write_register = lambda *args: False
    payload = json.dumps(
        {"object_type": "holding_register", "address": 10, "value": 54321}
    )
    assert not process_mqtt_command(
        "modpoll/meter/set", payload, False, "modpoll/+/set", [handler]
    )
    assert "Failed to write" in caplog.text and "54321" not in caplog.text


@pytest.mark.parametrize(
    "allow_write, access, level, text",
    [
        (False, "rw", "INFO", "Writing to devices is off"),
        (True, "rw", "INFO", "Writable points: 6"),
        (True, "r", "WARNING", "no point is declared writable"),
    ],
)
def test_one_line_at_start_says_whether_writing_is_on(
    monkeypatch, caplog, allow_write, access, level, text
):
    monkeypatch.setattr(main, "logger", main.logging.getLogger("modpoll.main"))
    handlers = [FakeHandler([make_device(name, access)]) for name in ("a", "b")]
    with caplog.at_level("DEBUG"):
        main._log_write_mode(allow_write, handlers)
    (record,) = caplog.records
    assert record.levelname == level and text in record.getMessage()
