"""Verification of a Thing Model against a real device and its report (POLL-02a, POLL-06).

With ``--report`` the read covers a small set of points (see ``choose_points``):
each block of the ``modpoll:acquisition`` plan that holds one of them is read
once, as a whole, read-only, without retries and with a bounded timeout. The
result per chosen point is recorded in a verification report whose format and
validation belong to modpoll-wot. The report holds no address,
Unit ID, serial number or value read; an identity point carries the constant of
the Thing Model it was compared with. A report shows two levels, communication
verified and value confirmed for each point the user names. Failures are reported as the device
answered them, and only a report whose points were all read and whose identity
points match can be uploaded; modpoll neither diagnoses nor changes the configuration.
"""

import hashlib
import json
import os
import shlex
import subprocess
import tempfile
import urllib.parse
import uuid
from datetime import datetime, timezone
from importlib.metadata import version as package_version
from pathlib import Path

import modpoll_wot
import requests

from . import __version__
from .arg_parser import get_parser
from .login import headers as api_headers

MAX_TIMEOUT = 10.0
MAX_POINTS = 32
# Shown with every report; a report never verifies a whole model.
NOT_PROVEN = (
    "A report says nothing about points it does not list, including the second and later "
    "channels of a group. A wrong address that answers also passes unless you compare the "
    "value, and a report cannot prove that a device was read."
)
CATALOG_ISSUES = "https://github.com/top-maker/open-modbus-catalog/issues/new"

TABLES = {
    1: "coils",
    2: "discrete inputs",
    3: "holding registers",
    4: "input registers",
}
# Exception names as the Modbus Application Protocol specification gives them.
EXCEPTIONS = {
    1: "illegal function",
    2: "illegal data address",
    3: "illegal data value",
    4: "server device failure",
    5: "acknowledge",
    6: "server device busy",
    8: "memory parity error",
    10: "gateway path unavailable",
    11: "gateway target device failed to respond",
}
# What each refusal of the upload means, by the problem code ModioHub answers with.
REFUSALS = {
    "not-full-read": "The server accepts only reports that list every point of the Thing Model, "
    "all read successfully. The report file is kept.",
    "identity-mismatch": "An identity point does not match the Thing Model, so the device may be a different product.",
    "identity-missing": "This product has identity points that the report does not include. "
    "Read them together with the other points.",
    "unknown-product": "The report does not match a catalog product.",
    "unknown-model": "The report does not match a catalog product.",
    "duplicate-point": "The report is damaged or was edited by hand. Read the device again.",
    "fingerprint-mismatch": "The report is damaged or was edited by hand. Read the device again.",
}


def validate_args(args):
    """Reject option combinations a command cannot honour, before anything is connected."""
    args.verify = args.report is not None
    if args.yes and args.upload is None and args.report is None:
        raise ValueError("--yes needs --report or --upload")
    if (args.confirm or args.reject) and not args.verify:
        raise ValueError("--confirm and --reject need --report")
    both = sorted(set(args.confirm) & set(args.reject))
    if both:
        raise ValueError(f"{', '.join(both)} cannot be both confirmed and rejected")
    if args.points is not None and not args.verify:
        raise ValueError("--points needs --report")
    if args.upload is not None and not args.verify:
        # Uploading a saved report does not read a device.
        if args.mqtt_host:
            raise ValueError("An uploaded report is not published to MQTT")
        if args.export:
            raise ValueError("An uploaded report has no snapshot to export")
        return
    sources = list(args.config or [])
    if not sources:
        raise ValueError("One of --config/-f is required")
    if not args.verify:
        return
    if args.mqtt_host:
        raise ValueError("A verification report is not published to MQTT")
    if args.udp:
        raise ValueError("A verification report supports Modbus TCP and RTU, not UDP")
    if args.serial and args.framer == "ascii":
        raise ValueError("A verification report supports Modbus RTU, not Modbus ASCII")
    if len(sources) != 1:
        raise ValueError("A verification report reads one Thing Model")
    if args.timeout > MAX_TIMEOUT:
        raise ValueError(
            f"--timeout is at most {MAX_TIMEOUT:g} seconds for a verification report"
        )
    args.once = True
    args.daemon = False


def resolve_models(args):
    """Fetch the Workspace Thing Models that are not files.

    The bytes go to ``args.model_payloads`` for the handlers, and where a
    verification model came from to ``args.model_source`` for the report.
    """
    args.model_payloads = {}
    for location in args.config or []:
        if location.startswith(modpoll_wot.REFERENCE_PREFIX):
            payload, details = fetch_workspace_model(location, timeout=args.timeout)
            args.model_payloads[location] = payload
            if args.verify:
                args.model_source = {"source": "workspace", "ref": details["ref"]}
                args.model_product = details["product"]


def fetch_workspace_model(text, *, timeout):
    """A custom Thing Model version of the user's Workspace: (bytes, {product, ref}).

    The login is used when there is one; a shared version can be read without it. The token only goes to the
    server it was issued for, and the download is checked against the SHA-256 the server states.
    """
    reference = modpoll_wot.parse_reference(text)
    server = modpoll_wot.active_server()
    session = modpoll_wot.load_session(server)
    token = session.token if session else None
    base = f"{server}/api/v1/thing-models/{reference.id}"

    def get(url):
        if not url.startswith(server + "/"):
            raise ValueError(f"{server} pointed to another address for {text}")
        try:
            return requests.get(url, headers=api_headers(token), timeout=timeout)
        except requests.RequestException as exc:
            raise ValueError(f"Could not reach {server}: {exc}") from exc

    response = get(base)
    if response.status_code == 401:
        raise ValueError("Your ModioHub login is no longer valid; run modpoll login")
    if response.status_code == 404:
        raise ValueError(
            f"No custom Thing Model {reference.id} is shared"
            + (" or yours" if token else "; run modpoll login if it is yours")
        )
    _check_server(response, server)
    thing_model = response.json()
    versions = {str(version["version"]): version for version in thing_model["versions"]}
    version = (
        versions.get(reference.version)
        if reference.version != "latest"
        else thing_model["versions"][0]
    )
    if version is None:
        raise ValueError(f"{text} has no version {reference.version}")
    response = get(version["fileUrl"])
    _check_server(response, server)
    payload = response.content
    if hashlib.sha256(payload).hexdigest() != version["sha256"]:
        raise ValueError(f"{text} does not match the SHA-256 {server} reports for it")
    return payload, {
        "product": thing_model["productId"],
        "ref": f"{reference.id}@{version['version']}",
    }


def _check_server(response, server):
    if not response.ok:
        raise ValueError(f"{server} answered {response.status_code}")


def upload_report(report, *, timeout):
    """Upload a report as the signed-in user; returns the stored report summary."""
    server = modpoll_wot.active_server()
    session = modpoll_wot.load_session(server)
    if session is None:
        raise ValueError(f"Sign in to {server} first with modpoll login")
    try:
        response = requests.post(
            f"{server}/api/v1/reports",
            json=report,
            timeout=timeout,
            headers={
                **api_headers(session.token),
                "Idempotency-Key": str(uuid.uuid4()),
            },
        )
    except requests.RequestException as exc:
        raise ValueError(f"Could not reach {server}: {exc}") from exc
    if response.status_code == 401:
        raise ValueError("Your ModioHub login is no longer valid; run modpoll login")
    if not response.ok:
        body = (
            response.json()
            if "json" in response.headers.get("Content-Type", "")
            else {}
        )
        code = body.get("code")
        message = REFUSALS.get(code) or body.get("detail") or response.status_code
        if code in ("unknown-product", "unknown-model"):
            message = f"{message} Request the product in the catalog: {catalog_request(report)}"
        if code not in REFUSALS and response.status_code in (400, 422):
            message = (
                f"{message} The server may not accept report version "
                f"{report.get('reportVersion', modpoll_wot.REPORT_VERSION)} yet. Keep the "
                "report file and upload it later with modpoll --upload FILE."
            )
        raise ValueError(f"{server} refused the report: {message}")
    return response.json()


def _api(method, path, *, timeout, **kwargs):
    """A call to the public ModioHub API: (server, decoded JSON)."""
    server = modpoll_wot.active_server()
    try:
        response = requests.request(
            method,
            f"{server}/api/v1{path}",
            timeout=timeout,
            headers=api_headers(None),
            **kwargs,
        )
    except requests.RequestException as exc:
        raise ValueError(f"Could not reach {server}: {exc}") from exc
    _check_server(response, server)
    return response.json()


def matched_products(report, *, timeout):
    """Catalog products whose baseline Thing Models share point fingerprints with the report.

    Each is {productId, matched, readablePoints, exact}, the closest first.
    """
    fingerprints = [point["fingerprint"] for point in report["points"]]
    return _api(
        "POST", "/products/match", timeout=timeout, json={"fingerprints": fingerprints}
    )


def search_products(text, *, timeout):
    """Catalog products whose model number, alias or manufacturer matches the text: [(id, label)]."""
    found = _api("GET", "/products", timeout=timeout, params={"q": text, "limit": 5})
    return [
        (item["id"], f"{item['modelNumber']} ({item['manufacturer']['name']['en']})")
        for item in found["items"]
    ]


def catalog_request(report):
    """A prefilled catalog issue for a product the catalog does not have; no values or addresses."""
    body = (
        "A verification report matches no catalog product.\n\n"
        f"- Model fingerprint: `{report['model']['fingerprint']}`\n"
        f"- Points: {len(report['points'])}\n"
        f"- Tool: {report['tool']['name']} {report['tool']['version']}\n\n"
        "Attach the report file and name the product and its documents."
    )
    query = urllib.parse.urlencode(
        {"template": "product-feedback.md", "title": "Product request", "body": body}
    )
    return f"{CATALOG_ISSUES}?{query}"


def choose_points(payload, named):
    """The names of the points a report reads, in model order.

    ``named`` are the points of ``--points``, or None. Without it a model with reading
    tags gives its tagged points, of each group of numbered readings only the lowest
    number, and a model without tags gives every point. The identity points are always
    added. A choice that cannot be reported raises ValueError.
    """
    readable = list(modpoll_wot.point_fingerprints(payload))
    identity = set(modpoll_wot.identity_constants(payload))
    tags = modpoll_wot.reading_tags(payload)
    if named is not None:
        unknown = sorted(set(named) - set(readable))
        if unknown:
            raise ValueError(f"No readable point named {', '.join(unknown)}")
        if not named:
            raise ValueError("--points names no point")
        chosen = set(named)
    elif tags:
        lowest = {group: min(members)[1] for group, members in _groups(tags).items()}
        chosen = {
            name
            for name, tag in tags.items()
            if tag.group is None or lowest[tag.group] == name
        }
    else:
        chosen = set(readable)
    chosen |= identity
    return [name for name in readable if name in chosen]


def _groups(tags):
    """{group: [(channel, point name)]} of the numbered readings, in model order."""
    groups = {}
    for name, tag in tags.items():
        if tag.group is not None:
            groups.setdefault(tag.group, []).append((tag.channel, name))
    return groups


def _command_with_points(argv, payload, judged):
    """This command with --points naming a few points of the model, or None.

    The options come from the parser's own actions, so every spelling of one is
    recognized. MQTT options, which may hold a password, are left out, and so is
    --export: it needs every block, which a few points may not cover.
    """
    readable = list(modpoll_wot.point_fingerprints(payload))
    identity = modpoll_wot.identity_constants(payload)
    # A comma separates names, and a leading hyphen would read as an option.
    usable = [n for n in readable if "," not in n and not n.startswith("-")]
    wanted = [n for n in usable if n in judged]
    wanted += [n for n in usable if n not in identity and n not in wanted][:3]
    names = wanted[: max(MAX_POINTS - len(identity), 0)] or usable[:1]
    if not names:
        return None
    parser = get_parser()
    args = parser.parse_args(argv)
    words = []
    # argparse has no public list of the actions of a parser.
    for action in parser._actions:
        value = getattr(args, action.dest, None)
        if action.dest.startswith("mqtt_") or action.dest in ("export", "points"):
            continue
        if value is None or value == action.default:
            continue
        flag = action.option_strings[0]
        if action.nargs == 0:
            words.append(flag)
        elif action.nargs == "+":
            words += [flag, *value]
        else:
            # --param is repeated; a bare --report has the value "".
            for item in value if isinstance(value, list) else [value]:
                text = str(item)
                if text.startswith("-") and text != "-":
                    words.append(f"{action.option_strings[-1]}={text}")
                else:
                    words += [flag, text] if text else [flag]
    command = ["modpoll", *words, "--points", ",".join(names)]
    return subprocess.list2cmdline(command) if os.name == "nt" else shlex.join(command)


def restrict_read(handler, args, argv):
    """Limit the read about to run to the chosen points, or raise ValueError.

    ``args.report_points`` gets the chosen names. Blocks without one are not read.
    """
    payload = handler.model_bytes
    judged = [*args.confirm, *args.reject]
    readable = modpoll_wot.point_fingerprints(payload)
    for option, names in (("--confirm", args.confirm), ("--reject", args.reject)):
        # "all" once meant every point; it is now only the name of a point.
        if "all" in names and "all" not in readable:
            raise ValueError(
                f"{option} all was removed. Name each point you compared with the "
                f"device ({option} NAME NAME ...), or run on a terminal and answer "
                "the questions about the values."
            )
    chosen = choose_points(payload, args.points)
    if args.points is None:
        tagged = bool(modpoll_wot.reading_tags(payload))
        if len(chosen) > MAX_POINTS:
            why = (
                f"The reading tags and identity points of this Thing Model give {len(chosen)} points"
                if tagged
                else f"This Thing Model has {len(chosen)} readable points and no reading tags"
            )
            command = _command_with_points(argv, payload, judged)
            raise ValueError(
                f"{why}, and a report holds at most {MAX_POINTS}. "
                + (
                    "Name the points to read with --points NAME,... (the property "
                    f"names of the Thing Model), for example:\n  {command}"
                    if command
                    else "No command can be suggested: --points separates names by "
                    "commas, and no point name of this Thing Model can be written there."
                )
            )
    elif len(chosen) > MAX_POINTS:
        raise ValueError(
            f"--points and the identity points give {len(chosen)} points, "
            f"and a report holds at most {MAX_POINTS}"
        )
    unknown = sorted(set(judged) - set(readable))
    if unknown:
        raise ValueError(f"No readable point named {', '.join(unknown)}")
    unread = sorted(set(judged) - set(chosen))
    if unread:
        raise ValueError(
            f"Point {', '.join(unread)} is not read, so it cannot be confirmed or rejected; "
            "name it with --points"
        )
    args.report_points = chosen
    left_out = False
    for device in handler.get_device_list():
        device.shown = set(chosen)
        for poller in device.pollerList:
            poller.chosen = {p.name for p in poller.readablePoints} & device.shown
            poller.disabled = not poller.chosen
            left_out = left_out or poller.disabled
    if args.export and left_out:
        raise ValueError(
            "--export cannot be used with this --report: the read leaves out blocks of "
            "the Thing Model. Export in a run without --report."
        )


def _transport(args):
    return "rtu" if args.serial else "tcp"


def _points(handler):
    """The poller of each readable point, by name."""
    pollers = {}
    for device in handler.get_device_list():
        for poller in device.pollerList:
            for point in poller.readablePoints:
                pollers[point.name] = poller
    return pollers


def build_report(handler, args):
    """The verification report of the read that just ran, checked against the model by modpoll-wot."""
    payload = handler.model_bytes
    fingerprints = modpoll_wot.point_fingerprints(payload)
    pollers = _points(handler)
    points_by_name = {
        point.name: point
        for device in handler.get_device_list()
        for point in device.points.values()
    }
    judged = {name: "confirmed" for name in args.confirm}
    judged.update({name: "rejected" for name in args.reject})
    constants = modpoll_wot.identity_constants(payload)
    points = []
    for name in args.report_points:
        fingerprint = fingerprints[name]
        poller = pollers.get(name)
        point = {"property": name, "fingerprint": fingerprint}
        if poller is None:
            point["read"] = "not-tested"
        elif poller.failure is not None:
            point["read"], code = poller.failure
            if code is not None:
                point["exceptionCode"] = code
        elif points_by_name[name].valid_this_poll:
            point["read"] = "ok"
        else:
            # The device answered but the answer could not be decoded as this point.
            point["read"] = "not-tested"
        read_ok = point["read"] == "ok"
        point["expected"] = judged.get(name, "unchecked") if read_ok else "unchecked"
        if read_ok and name in constants:
            point["identity"] = modpoll_wot.identity_result(
                constants[name], points_by_name[name].val
            )
            # The constant of the Thing Model, never the value read.
            point["const"] = constants[name]
        points.append(point)
    product = getattr(args, "model_product", None)
    report = {
        "reportVersion": modpoll_wot.REPORT_VERSION,
        **({"product": product} if product else {}),
        "model": {
            "sha256": hashlib.sha256(payload).hexdigest(),
            "fingerprint": modpoll_wot.model_fingerprint(payload),
            **(getattr(args, "model_source", None) or {"source": "local"}),
        },
        "tool": {
            "name": "modpoll",
            "version": __version__,
            "interpreter": package_version("modpoll-wot"),
        },
        "transport": _transport(args),
        "date": datetime.now(timezone.utc).date().isoformat(),
        "points": points,
    }
    modpoll_wot.validate_report(report, model=payload)
    return report


def load_report(target):
    """The verification report in a file, validated with modpoll-wot (no model bytes at hand)."""
    try:
        text = Path(target).read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"{target} cannot be read: {exc}") from exc
    try:
        report = json.loads(text)
    except ValueError as exc:
        raise ValueError(f"{target} is not JSON: {exc}") from exc
    version = report.get("reportVersion") if isinstance(report, dict) else None
    if isinstance(version, int) and 0 < version < modpoll_wot.REPORT_VERSION:
        raise ValueError(
            f"{target} was written by an older modpoll (report version {version}). "
            "Read the device again."
        )
    try:
        modpoll_wot.validate_report(report)
    except modpoll_wot.ReportError as exc:
        raise ValueError(f"{target} is not a verification report: {exc}") from exc
    return report


def all_read(report):
    """Every point of the report was read; the receiving service judges its coverage."""
    return all(point["read"] == "ok" for point in report["points"])


def refusal(report):
    """Why this report cannot be uploaded, or None: it needs every point read and matching."""
    if not all_read(report):
        ok = sum(point["read"] == "ok" for point in report["points"])
        return (
            f"Only {ok} of {len(report['points'])} points in the report were read. "
            "A report can be uploaded only when every one of them was read."
        )
    mismatched = [
        p["property"] for p in report["points"] if p.get("identity") == "mismatch"
    ]
    if mismatched:
        return (
            f"Identity point {', '.join(mismatched)} does not match the Thing Model, "
            "so the device may be a different product. The report cannot be uploaded."
        )
    return None


def _span(poller):
    last = poller.start_address + poller.size - 1
    addresses = (
        f"{poller.start_address}-{last}" if last > poller.start_address else str(last)
    )
    return f"{TABLES[poller.fc]} {addresses}"


def _numbers(values):
    """Sorted numbers with runs shortened: "2, 5, 7-8"."""
    runs = []
    for value in values:
        if runs and value == runs[-1][1] + 1:
            runs[-1][1] = value
        else:
            runs.append([value, value])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in runs)


def failure_lines(handler):
    """What went wrong in the read, as the device answered, one line per group or point.

    Groups are numbered in ``modpoll:acquisition`` order from 1, with the
    zero-based addresses of the Thing Model. Nothing is inferred about why.
    """
    lines = []
    for device in handler.get_device_list():
        pollers = device.pollerList
        total = len(pollers)
        skipped = [index for index, poller in enumerate(pollers, 1) if poller.skipped]
        for index, poller in enumerate(pollers, 1):
            where = f"Group {index} of {total} ({_span(poller)})"
            if poller.failure is not None:
                kind, code = poller.failure
                if kind == "exception":
                    name = EXCEPTIONS.get(code)
                    lines.append(
                        f"{where}: exception code {code:02X}"
                        + (f" ({name})." if name else ".")
                    )
                else:
                    lines.append(f"{where}: no response.")
            elif not poller.skipped:
                lines.extend(
                    f"Point {point.name} (group {index}): the answer could not be decoded as {point.dtype}."
                    for point in poller.readablePoints
                    if point.name in poller.chosen and not point.valid_this_poll
                )
        if skipped:
            word = "Group" if len(skipped) == 1 else "Groups"
            lines.append(f"{word} {_numbers(skipped)} of {total}: not tried.")
    return lines


def channel_lines(handler, report):
    """For each group of numbered readings, which numbers were read and which were not."""
    read = {point["property"] for point in report["points"] if point["read"] == "ok"}
    lines = []
    for group, members in _groups(
        modpoll_wot.reading_tags(handler.model_bytes)
    ).items():
        done = sorted(channel for channel, name in members if name in read)
        rest = sorted(channel for channel, name in members if name not in read)
        line = f"{group}: {_numbers(done) or 'none'} read"
        lines.append(line + (f"; {_numbers(rest)} not verified." if rest else "."))
    return lines


def coverage_line(handler, report):
    """How much of the model the report lists, or None when it lists every readable point."""
    readable = len(modpoll_wot.point_fingerprints(handler.model_bytes))
    listed = len(report["points"])
    if listed == readable:
        return None
    return f"The report lists {listed} of the {readable} readable points of the Thing Model."


def unjudged_line(args, report):
    """The points named with --confirm or --reject whose read failed, or None."""
    named = {*args.confirm, *args.reject}
    failed = [
        p["property"]
        for p in report["points"]
        if p["property"] in named and p["read"] != "ok"
    ]
    return f"Not judged, because not read: {', '.join(failed)}." if failed else None


def identity_lines(handler, report):
    """The identity points that did not match: the value read and the value the Thing Model gives."""
    constants = modpoll_wot.identity_constants(handler.model_bytes)
    values = {
        point.name: point.val
        for device in handler.get_device_list()
        for point in device.points.values()
    }
    return [
        f"Identity point {p['property']}: read {values[p['property']]!r}, "
        f"the Thing Model expects {constants[p['property']]!r}."
        for p in report["points"]
        if p.get("identity") == "mismatch"
    ]


def write_report(report, target):
    """Print the report for review, or write it atomically to a file; '-' means standard output."""
    text = json.dumps(report, indent=2) + "\n"
    if target == "-":
        print(text, end="")
        return
    path = Path(target)
    fd, temporary = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            output.write(text)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def summary(report):
    """Whether the report shows the level "communication verified" for its points."""
    ok = sum(point["read"] == "ok" for point in report["points"])
    total = len(report["points"])
    if ok != total:
        return f"{ok} of {total} points in the report were read."
    if any(point.get("identity") == "mismatch" for point in report["points"]):
        return (
            f"All {total} points in the report were read; communication is not "
            "verified, because an identity point does not match."
        )
    return f"Communication verified: all {total} points in the report were read."


def judgment_lines(report):
    """The level "value confirmed": the points the user named, and those found wrong."""
    named = {
        expected: [p["property"] for p in report["points"] if p["expected"] == expected]
        for expected in ("confirmed", "rejected")
    }
    lines = [f"Value confirmed: {', '.join(named['confirmed']) or 'no point'}."]
    if named["rejected"]:
        lines.append(f"Value rejected: {', '.join(named['rejected'])}.")
    return lines


def values_to_judge(handler, report):
    """{point name: value read with its unit} of the points not yet confirmed or rejected."""
    points = {
        point.name: point
        for device in handler.get_device_list()
        for point in device.points.values()
    }
    values = {}
    for entry in report["points"]:
        if entry["read"] == "ok" and entry["expected"] == "unchecked":
            point = points[entry["property"]]
            text = repr(point.val) if isinstance(point.val, str) else str(point.val)
            values[point.name] = f"{text} {point.unit}" if point.unit else text
    return values
