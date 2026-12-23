"""The table of stable and experimental parts in CONTRACT.md covers the public Python names."""

from pathlib import Path
import re

import modpoll_wot

CONTRACT = Path(__file__).parents[1] / "CONTRACT.md"
HEADER = "| | Stable from 1.0.0 | Experimental |"


def python_names():
    """The names in the two columns of the "Python names" row, as written."""
    lines = CONTRACT.read_text(encoding="utf-8").splitlines()
    table = lines[lines.index(HEADER) + 2 :]
    row = next(line for line in table if line.startswith("| Python names |"))
    _, _, stable, experimental, _ = row.split("|")
    return [
        name for cell in (stable, experimental) for name in re.findall(r"`([^`]+)`", cell)
    ]


def test_every_exported_name_is_in_exactly_one_column():
    assert sorted(python_names()) == sorted(modpoll_wot.__all__)
