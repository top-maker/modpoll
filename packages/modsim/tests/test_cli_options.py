"""What the command line of modsim shows and accepts."""

import re

import pytest

from modsim import commands, utils


def parsers():
    managed = commands.parser()
    (actions,) = [a for a in managed._actions if a.dest == "action"]
    return [utils.get_parser(), managed, *actions.choices.values()]


@pytest.mark.parametrize("parser", parsers(), ids=lambda parser: parser.prog)
def test_every_option_in_the_help_exists_and_sign_in_is_hidden(parser):
    # --data names an option of modpoll.
    text = " ".join(parser.format_help().split()).replace("modpoll --export", "")
    existing = {name for action in parser._actions for name in action.option_strings}
    # "modsim COMMAND --help" names an option of every command.
    assert set(re.findall(r"--[a-z][a-z0-9-]*", text)) - existing == set()
    assert [
        word for word in ("login", "logout", "modiohub") if word in text.lower()
    ] == []


@pytest.mark.parametrize("option", ["--store", "--slaves", "--context"])
def test_removed_options_are_unknown(option, capsys):
    with pytest.raises(SystemExit) as exit_info:
        utils.get_parser().parse_args([option, "1"])
    assert exit_info.value.code == 2
    assert "unrecognized arguments" in capsys.readouterr().err
