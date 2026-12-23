"""What the command line shows, what it still accepts, and where the MQTT password comes from."""

import argparse
import re
import sys

import pytest

from modpoll import main
from modpoll.arg_parser import get_parser

HIDDEN = ("login", "logout", "--upload", "--yes", "modiohub")


def options_of(parser):
    return {name for action in parser._actions for name in action.option_strings}


def test_help_leaves_out_the_hidden_options():
    text = get_parser().format_help()
    assert [word for word in HIDDEN if word in text.lower()] == []


def test_hidden_options_still_parse():
    args = get_parser().parse_args(
        ["-f", "modiohub:k3x9f2m7q4a8n5bd@latest", "--upload", "r.json", "--yes"]
    )
    assert args.config == ["modiohub:k3x9f2m7q4a8n5bd@latest"]
    assert (args.upload, args.yes) == ("r.json", True)


def test_every_option_in_the_help_exists():
    parser = get_parser()
    named = set(re.findall(r"--[a-z][a-z0-9-]*", parser.format_help()))
    assert named - options_of(parser) == set()


@pytest.mark.parametrize("option", ["--report", "--points", "--confirm", "--reject"])
def test_verification_options_are_marked_experimental(option):
    (action,) = [a for a in get_parser()._actions if option in a.option_strings]
    assert action.help is not argparse.SUPPRESS
    assert "Experimental" in action.help


@pytest.mark.parametrize(
    "variable, arguments, expected",
    [
        ("from-env", [], "from-env"),
        ("from-env", ["--mqtt-pass", "from-argument"], "from-argument"),
        ("", [], None),
        (None, [], None),
    ],
)
def test_mqtt_password(monkeypatch, capsys, caplog, variable, arguments, expected):
    seen = []

    class Handler:
        def __init__(self, name, host, port, user, password, *args, **kwargs):
            seen.append(password)

        def setup(self):
            return False

        def close(self):
            pass

    if variable is None:
        monkeypatch.delenv("MODPOLL_MQTT_PASSWORD", raising=False)
    else:
        monkeypatch.setenv("MODPOLL_MQTT_PASSWORD", variable)
    monkeypatch.setattr(main, "MqttHandler", Handler)
    monkeypatch.setattr(main, "logger", None)
    monkeypatch.setattr(
        sys,
        "argv",
        ["modpoll", "-f", "x.json", "--mqtt-host", "broker", "--loglevel", "DEBUG"]
        + arguments,
    )
    with caplog.at_level("DEBUG"), pytest.raises(SystemExit):
        main.app()
    assert seen == [expected]
    output = capsys.readouterr()
    for secret in ("from-env", "from-argument"):
        assert secret not in output.out + output.err + caplog.text
