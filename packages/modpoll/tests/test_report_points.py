"""Which points ``modpoll --report`` reads, run against a device that records the requests."""

import json
import shlex
import subprocess
import sys

import modpoll_wot
import pytest

from .recording_device import recording_device
from .wot_helpers import meter_model, raw_form


def block(address, *names):
    return {
        "modv:entity": "HoldingRegister",
        "modv:address": address,
        "modv:quantity": len(names),
        "modpoll:members": list(names),
    }


def model(*blocks, tags=None, consts=()):
    """uint16 points, grouped into the given (address, names) blocks."""
    document = meter_model("meter")
    document["properties"] = {}
    for address, names in blocks:
        for offset, name in enumerate(names):
            prop = {
                "type": "integer",
                "readOnly": True,
                "forms": [raw_form("uint16", address + offset)],
            }
            if name in (tags or {}):
                prop["@type"] = "modpoll:reading/" + tags[name]
            if name in consts:
                prop["const"] = 0
            document["properties"][name] = prop
    document["modpoll:acquisition"] = [
        block(address, *names) for address, names in blocks
    ]
    return document


def plain(count):
    """``count`` untagged points p1, p2, ..., each in a block of its own."""
    return model(*((10 * n, [f"p{n}"]) for n in range(1, count + 1)))


def grouped(*channels, extra=None):
    """One point per channel of the group pv-voltage/mppt, each in a block of its own."""
    tags = {f"ch{n}": f"pv-voltage/mppt-{n}" for n in channels}
    blocks = [(10 * n + 10, [f"ch{n}"]) for n in channels]
    if extra:
        tags["extra"] = extra
        blocks.append((500, ["extra"]))
    return model(*blocks, tags=tags)


class Run:
    def __init__(self, tmp_path, document, *options, device=None):
        path = tmp_path / "meter.tm.json"
        path.write_text(json.dumps(document))
        self.argv = ["-f", str(path), "--interval", "0", "--timeout", "0.3", *options]
        self.tmp_path = tmp_path
        self.run(device or {})

    def run(self, device, argv=None):
        report = self.tmp_path / "report.json"
        report.unlink(missing_ok=True)
        with recording_device(**device) as (port, requests):
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "modpoll",
                    "--tcp",
                    "127.0.0.1",
                    "--tcp-port",
                    str(port),
                    *(argv or [*self.argv, "--report", str(report)]),
                ],
                capture_output=True,
                text=True,
                timeout=60,
                cwd=self.tmp_path,
                stdin=subprocess.DEVNULL,
            )
        self.code, self.out, self.err = result.returncode, result.stdout, result.stderr
        self.requests = [address for _, address, _ in requests]
        self.report = json.loads(report.read_text()) if report.is_file() else None
        if self.report:
            self.points = [p["property"] for p in self.report["points"]]
            self.results = [p["read"] for p in self.report["points"]]


def test_tags_choose_the_tagged_and_the_identity_points(tmp_path):
    document = model(
        (0, ["code", "spare1"]),
        (10, ["v1", "v2"]),
        (20, ["spare2"]),
        (30, ["i1"]),
        tags={"v1": "voltage/l1-n", "v2": "voltage/l2-n", "i1": "current/l1"},
        consts=["code"],
    )
    run = Run(tmp_path, document)
    assert run.code == 0, run.out + run.err
    assert run.requests == [0, 10, 30]
    assert run.points == ["code", "v1", "v2", "i1"]
    modpoll_wot.validate_report(
        run.report, model=(tmp_path / "meter.tm.json").read_bytes()
    )
    assert "Communication verified: all 4 points in the report were read." in run.out
    assert "lists 4 of the 6 readable points" in run.out
    assert "says nothing about points it does not list" in run.out
    # The table holds what was read and nothing else.
    assert "v1" in run.out and "spare1" not in run.out


@pytest.mark.parametrize(
    "channels, read, line",
    [
        ((1,), "ch1", "pv-voltage/mppt: 1 read."),
        ((2, 1), "ch1", "pv-voltage/mppt: 1 read; 2 not verified."),
        (tuple(range(1, 11)), "ch1", "pv-voltage/mppt: 1 read; 2-10 not verified."),
        ((1, 2, 5, 7, 8), "ch1", "pv-voltage/mppt: 1 read; 2, 5, 7-8 not verified."),
        ((0, 1, 2), "ch0", "pv-voltage/mppt: 0 read; 1-2 not verified."),
        ((10, 9, 11), "ch9", "pv-voltage/mppt: 9 read; 10-11 not verified."),
        ((11, 10), "ch10", "pv-voltage/mppt: 10 read; 11 not verified."),
    ],
)
def test_the_lowest_number_of_a_group_is_read(tmp_path, channels, read, line):
    run = Run(tmp_path, grouped(*channels))
    assert run.code == 0, run.out + run.err
    assert run.points == [read]
    assert run.requests == [10 * int(read[2:]) + 10]
    assert line in run.out


def test_a_reading_without_number_is_not_part_of_the_group(tmp_path):
    run = Run(tmp_path, grouped(1, 2, extra="pv-voltage/mppt"))
    assert run.points == ["ch1", "extra"]


def test_named_points_choose_from_any_model(tmp_path):
    document = model(
        (0, ["code"]),
        (10, ["ch1"]),
        (20, ["ch2"]),
        (30, ["other"]),
        tags={"ch1": "pv-voltage/mppt-1", "ch2": "pv-voltage/mppt-2"},
        consts=["code"],
    )
    options = ["--points", "other,ch2", "--confirm", "code", "ch2", "other"]
    run = Run(tmp_path, document, *options)
    assert run.code == 0, run.out + run.err
    assert run.points == ["code", "ch2", "other"]
    assert run.requests == [0, 20, 30]
    assert "pv-voltage/mppt: 2 read; 1 not verified." in run.out
    assert [p["expected"] for p in run.report["points"]] == ["confirmed"] * 3


def test_32_untagged_points_are_all_read(tmp_path):
    run = Run(tmp_path, plain(32))
    assert run.code == 0, run.out + run.err
    assert len(run.points) == len(run.requests) == 32


@pytest.mark.parametrize(
    "extra",
    [
        [],
        ["--export", "values.json"],
        ["-ovalues.json"],
        ["--confirm", "p33"],
        ["--mqtt-user", "S3CRET", "--mqtt-pass", "S3CRET"],
        ["--mqtt-pass=S3CRET", "--mqtt-cl=S3CRET"],
        ["--mqtt-pa", "S3CRET", "--mqtt-use-tls", "--mqtt-po", "8883"],
    ],
)
def test_33_untagged_points_need_names_and_the_shown_command_works(tmp_path, extra):
    run = Run(tmp_path, plain(33), *extra)
    assert run.code == 2 and run.requests == [] and run.report is None
    assert "33 readable points" in run.err and "--points" in run.err
    (command,) = [
        line.strip()
        for line in run.err.splitlines()
        if line.strip().startswith("modpoll ")
    ]
    words = shlex.split(command)
    assert "S3CRET" not in run.out + run.err and "--mqtt" not in command
    # The command carries the device's address; this run has a device of its own.
    for flag in ("--tcp", "--tcp-port"):
        at = words.index(flag)
        del words[at : at + 2]
    run.run({}, argv=words[1:])
    assert run.code == 0, run.out + run.err
    assert run.requests


def test_names_with_commas_give_no_command_to_copy(tmp_path):
    document = model(*((10 * n, [f"p,{n}"]) for n in range(1, 34)))
    run = Run(tmp_path, document)
    assert run.code == 2 and run.requests == []
    assert "33 readable points" in run.err and "separates names by commas" in run.err
    assert "modpoll " not in run.err and "for example" not in run.err


@pytest.mark.parametrize(
    "document, options, message",
    [
        (plain(3), ["--points", "p1,nope"], "No readable point named nope"),
        (plain(3), ["--points", ","], "--points names no point"),
        (
            plain(33),
            ["--points", ",".join(f"p{n}" for n in range(1, 34))],
            "33 points, and a report holds at most 32",
        ),
        (
            model(
                *((10 * n, [f"p{n}"]) for n in range(33)),
                tags={f"p{n}": f"reading-{chr(97 + n % 26)}/x{n}y" for n in range(33)},
            ),
            [],
            "33 points, and a report holds at most 32",
        ),
        (plain(3), ["--points", "p1", "--confirm", "p2"], "p2 is not read"),
        (plain(3), ["--reject", "nope"], "No readable point named nope"),
        (plain(3), ["--confirm", "all"], "--confirm all was removed"),
        (plain(33), ["--confirm", "all"], "--confirm all was removed"),
        (plain(3), ["--reject", "all"], "--reject all was removed"),
        (plain(3), ["--points", "p1", "--export", "v.json"], "--export"),
    ],
)
def test_a_choice_that_cannot_be_reported_is_refused_before_reading(
    tmp_path, document, options, message
):
    run = Run(tmp_path, document, *options)
    assert run.code == 2, run.out + run.err
    assert message in run.err
    assert run.requests == [] and run.report is None


def test_a_point_may_be_named_all(tmp_path):
    run = Run(tmp_path, model((0, ["all", "b"])), "--confirm", "all")
    assert run.code == 0, run.out + run.err
    assert [p["expected"] for p in run.report["points"]] == ["confirmed", "unchecked"]


def test_export_with_a_report_holds_every_point_of_the_blocks(tmp_path):
    document = model((0, ["a", "b"]))
    run = Run(tmp_path, document, "--points", "a", "--export", "values.json")
    assert run.code == 0, run.out + run.err
    assert json.loads((tmp_path / "values.json").read_text()) == {
        "meter": {"a": 0, "b": 0}
    }


def test_a_point_that_was_not_chosen_does_not_count(tmp_path):
    """The second point of the block reads as NaN, which cannot be reported."""
    document = model((0, ["a", "b"]))
    document["properties"]["b"] = {
        "type": "number",
        "readOnly": True,
        "forms": [raw_form("float32", 1)],
    }
    document["modpoll:acquisition"][0]["modv:quantity"] = 3
    run = Run(tmp_path, document, "--points", "a", device={"fill": 0xFF})
    assert run.code == 0, run.out + run.err
    assert run.results == ["ok"]


def three_blocks():
    return model((0, ["a"]), (10, ["skip"]), (20, ["b"]), (30, ["c"]))


@pytest.mark.parametrize(
    "device, requests, results, lines",
    [
        (
            {"refuse": [0]},
            [0, 20, 30],
            ["exception", "ok", "ok"],
            ["Group 1 of 4 (holding registers 0): exception code 02"],
        ),
        (
            {"ignore": [0]},
            [0],
            ["no-response", "not-tested", "not-tested"],
            [
                "Group 1 of 4 (holding registers 0): no response.",
                "Groups 3-4 of 4: not tried.",
            ],
        ),
        (
            {"ignore": [20]},
            [0, 20, 30],
            ["ok", "no-response", "ok"],
            ["Group 3 of 4 (holding registers 20): no response."],
        ),
        ({"refuse": [10], "ignore": [10]}, [0, 20, 30], ["ok"] * 3, []),
    ],
)
def test_failures_of_the_chosen_blocks(tmp_path, device, requests, results, lines):
    run = Run(tmp_path, three_blocks(), "--points", "a,b,c", device=device)
    assert run.requests == requests
    assert run.results == results
    assert run.code == (0 if results == ["ok"] * 3 else 1)
    assert all(line in run.out for line in lines)
    assert "Group 2 of 4" not in run.out
