import json
import logging
import os
import signal
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from modpoll_wot import AcquisitionError

from .arg_parser import get_parser
from .mqtt_task import MqttHandler
from .modbus_task import (
    export_modbus_handlers,
    setup_modbus_handlers,
    snapshot_timestamp_conflicts,
)

from . import __version__, login, verification
from .write_access import writable_points, write_refusal
from .utils import set_threading_event, delay_thread, on_threading_event, get_utc_time


LOG_SIMPLE = "%(asctime)s | %(levelname).1s | %(name)s | %(message)s"
logger = None


def _device_from_topic(topic_pattern, topic):
    """Match an MQTT subscription filter and return its first + level."""
    pattern_levels = topic_pattern.split("/")
    topic_levels = topic.split("/")
    device_name = None

    for index, level in enumerate(pattern_levels):
        if level == "#":
            if index != len(pattern_levels) - 1 or len(topic_levels) < index:
                return None
            return device_name
        if index >= len(topic_levels):
            return None
        if level == "+":
            if device_name is None:
                device_name = topic_levels[index]
        elif "+" in level or "#" in level or level != topic_levels[index]:
            return None

    if len(pattern_levels) != len(topic_levels):
        return None
    return device_name


def process_mqtt_command(topic, payload, retained, topic_pattern, handlers):
    """Validate and dispatch one MQTT write command without leaking input errors."""
    command_logger = logger or logging.getLogger(__name__)
    if retained:
        command_logger.warning("Ignoring retained MQTT write command on %s", topic)
        return False

    device_name = _device_from_topic(topic_pattern, topic)
    if device_name is None:
        command_logger.error("MQTT topic does not identify one device: %s", topic)
        return False

    try:
        if isinstance(payload, bytes) and len(payload) > 65536:
            raise ValueError("Payload exceeds 65536 bytes")
        command = json.loads(payload)
        if not isinstance(command, dict):
            raise ValueError("Payload must be a JSON object")
        object_type = command["object_type"]
        address = command["address"]
        value = command["value"]
        if type(address) is not int or not 0 <= address <= 65535:
            raise ValueError("Address must be an integer between 0 and 65535")
        if object_type == "coil":
            if type(value) not in (bool, int) or value not in (0, 1):
                raise ValueError("Coil value must be boolean or 0/1")
        elif object_type == "holding_register":
            if isinstance(value, list):
                if (
                    not value
                    or len(value) > 123
                    or any(
                        type(item) is not int or not 0 <= item <= 65535
                        for item in value
                    )
                    or address + len(value) > 65536
                ):
                    raise ValueError("Invalid holding register values or span")
            elif type(value) is not int or not 0 <= value <= 65535:
                raise ValueError(
                    "Register value must be an integer between 0 and 65535"
                )
        else:
            raise ValueError("Unsupported Modbus object_type")
    except (
        KeyError,
        TypeError,
        ValueError,
        UnicodeDecodeError,
        json.JSONDecodeError,
        RecursionError,
    ) as e:
        command_logger.warning("Ignoring invalid MQTT write command: %s", e)
        return False

    matches = [
        (handler, device)
        for handler in handlers
        for device in handler.get_device_list()
        if device.name == device_name
    ]
    if len(matches) != 1:
        command_logger.error(
            "Expected exactly one device named %s, found %d", device_name, len(matches)
        )
        return False

    handler, device = matches[0]
    count = len(value) if isinstance(value, list) else 1
    reason = write_refusal(device, object_type, address, count)
    if reason:
        command_logger.warning(
            "Refused an MQTT write command: device=%s, table=%s, address=%s: %s",
            device_name,
            object_type,
            address if count == 1 else f"{address}-{address + count - 1}",
            reason,
        )
        return False
    if object_type == "coil":
        success = handler.write_coil(device_name, address, value)
    else:
        success = handler.write_register(device_name, address, value)
    if not success:
        command_logger.warning(
            "Failed to write %s: device=%s, address=%s",
            object_type,
            device_name,
            address,
        )
    return success


def _log_write_mode(allow_write, handlers):
    if not allow_write:
        logger.info("Writing to devices is off.")
        return
    count = sum(
        len(writable_points(device))
        for handler in handlers
        for device in handler.get_device_list()
    )
    if count:
        logger.info("Writing to devices is on. Writable points: %d.", count)
    else:
        logger.warning(
            "Writing to devices is on, but no point is declared writable: "
            "every write command will be refused."
        )


def _ask_points(prompt, listed, taken=()):
    """The listed points the user names, asked again until every name is one of them."""
    while True:
        answer = input(prompt)
        names = [name.strip() for name in answer.split(",") if name.strip()]
        wrong = [name for name in names if name not in listed or name in taken]
        if not wrong:
            return names
        print(
            f"Cannot take {', '.join(wrong)}. Type names from the list, each in one "
            "answer only, separated by commas, or press Enter for none.",
            flush=True,
        )


def _ask_values(handler, report):
    """The names the user found right and wrong among the values read; both empty by default."""
    values = verification.values_to_judge(handler, report)
    if not values:
        return [], []
    print("\nValues read:", flush=True)
    for name, value in values.items():
        print(f"  {name}: {value}", flush=True)
    print(
        "Compare them with the device's display, a meter or a known signal.", flush=True
    )
    agreed = _ask_points("Points that agreed (names, Enter for none): ", values)
    wrong = _ask_points(
        "Points that were wrong (names, Enter for none): ", values, agreed
    )
    return agreed, wrong


def _finish_report(args, handler):
    """Report the verification read, save the report, and upload it with --upload.

    Failures are listed as the device answered them; a report with any, or
    with an identity point that does not match, is saved but never uploaded.
    On a terminal without --yes the points whose values agreed or were wrong,
    and the save location are asked interactively. The result is whether the report
    can be uploaded.
    """
    try:
        report = verification.build_report(handler, args)
    except (ValueError, OSError, AcquisitionError) as exc:
        logger.error("%s", exc)
        logger.debug("Report error details", exc_info=True)
        return False
    lines = [
        *verification.failure_lines(handler),
        verification.unjudged_line(args, report),
        *verification.identity_lines(handler, report),
        *verification.channel_lines(handler, report),
        verification.summary(report),
        verification.coverage_line(handler, report),
        verification.NOT_PROVEN,
    ]
    print("\n" + "\n".join(filter(None, lines)), flush=True)
    if sys.stdin.isatty() and not args.yes:
        agreed, wrong = _ask_values(handler, report)
        if agreed or wrong:
            args.confirm = [*args.confirm, *agreed]
            args.reject = [*args.reject, *wrong]
            try:
                report = verification.build_report(handler, args)
            except (ValueError, OSError, AcquisitionError) as exc:
                logger.error("%s", exc)
                logger.debug("Report error details", exc_info=True)
                return False
    print("\n".join(verification.judgment_lines(report)), flush=True)
    refused = verification.refusal(report)
    default = f"report-{datetime.now(timezone.utc).date().isoformat()}.json"
    if args.report == "":
        if args.yes:
            args.report = default  # --yes keeps the report under the default name
        elif not sys.stdin.isatty():
            logger.error("Add --report FILE when not running interactively.")
            return False
        else:
            args.report = input(f"Save the report to [{default}]: ").strip() or default
    if args.report:
        try:
            verification.write_report(report, args.report)
        except (ValueError, OSError) as exc:
            logger.error("%s", exc)
            logger.debug("Report write details", exc_info=True)
            return False
        if args.report != "-":
            print(
                f"Report written to {args.report}. It has no addresses, Unit IDs, "
                "serial numbers or values read; review it before sharing.",
                flush=True,
            )
    if refused is not None:
        uploading = args.upload is not None
        if not verification.all_read(report):
            if uploading:
                print(
                    "A report can be uploaded only when every one of its points was read.",
                    flush=True,
                )
        else:
            print(
                "The device may be a different product"
                + (", so the report cannot be uploaded." if uploading else "."),
                flush=True,
            )
        return False
    return args.upload is None or _upload(args, report)


def _ensure_login():
    """A session for the upload; without one, sign in with the browser right here.

    Without a terminal there is no one to approve the browser sign-in, so the
    caller gets an error instead (``--yes`` uploads require an existing login).
    """
    import modpoll_wot

    server = modpoll_wot.active_server()
    session = modpoll_wot.load_session(server)
    if session is None:
        if not sys.stdin.isatty():
            raise ValueError(
                f"Sign in to {server} first with modpoll login; "
                "an upload without questions needs an existing login."
            )
        print(f"Not signed in to {server}; starting the browser sign-in.", flush=True)
        login.login(server)
    else:
        who = f" as {session.github_user}" if session.github_user else ""
        print(f"Signed in to {server}{who}.", flush=True)


def _latest_report_file():
    """The newest report-*.json in the current directory, for the interactive --upload default."""
    candidates = sorted(
        Path.cwd().glob("report-*.json"), key=lambda path: path.stat().st_mtime
    )
    return str(candidates[-1]) if candidates else ""


def _upload_saved(args):
    """Upload a report saved earlier: choose the file, preview it, confirm, then upload."""
    target = args.upload
    if not target:
        if not sys.stdin.isatty():
            logger.error("Add --upload FILE when not running interactively.")
            return False
        default = _latest_report_file()
        prompt = "Report file to upload"
        prompt += f" [{default}]: " if default else ": "
        target = input(prompt).strip() or default
        if not target:
            logger.error("No report file given.")
            return False
    try:
        report = verification.load_report(target)
    except ValueError as exc:
        logger.error("%s", exc)
        logger.debug("Report load details", exc_info=True)
        return False
    print(verification.NOT_PROVEN, flush=True)
    return _upload(args, report)


def _choose(options):
    """The number the user picks from a printed list, or None for Enter."""
    for number, (_, label) in enumerate(options, 1):
        print(f"  {number}. {label}", flush=True)
    answer = input("Number of the product, or Enter for none: ").strip()
    if answer.isdigit() and 1 <= int(answer) <= len(options):
        return options[int(answer) - 1][0]
    return None


def _identify_product(args, report):
    """The report with the product it belongs to, or None when no catalog product fits.

    A Workspace model names its product; otherwise the matched products of the
    point fingerprints decide: an exact model is identified by ModioHub, and
    a report whose points all belong to one baseline gets that product. Other
    cases are chosen interactively, from the matches or a search.
    """
    if "product" in report:
        return report
    matches = verification.matched_products(report, timeout=args.timeout)
    if any(match["exact"] for match in matches):
        return report
    total = len(report["points"])
    if len(matches) == 1 and matches[0]["matched"] == total:
        print(
            f"Product: {matches[0]['productId']} (all {total} points are in its baseline Thing Model).",
            flush=True,
        )
        return {**report, "product": matches[0]["productId"]}
    interactive = sys.stdin.isatty() and not args.yes
    if matches:
        print(
            "ModioHub does not know this Thing Model. Products that share points with it:",
            flush=True,
        )
        options = [
            (
                m["productId"],
                f"{m['productId']}: {m['matched']} of {total} points match",
            )
            for m in matches
        ]
        if not interactive:
            for _, label in options:
                print(f"  {label}", flush=True)
            logger.error("Upload interactively to choose the product.")
            return None
        product = _choose(options)
        if product:
            return {**report, "product": product}
    elif not interactive:
        logger.error("The report does not match a catalog product.")
    while interactive:
        text = input("Model number to search, or Enter to stop: ").strip()
        if not text:
            break
        found = verification.search_products(text, timeout=args.timeout)
        if not found:
            print("No product found.", flush=True)
            continue
        product = _choose(found)
        if product:
            return {**report, "product": product}
    print(
        "Not uploaded. Request the product in the catalog and attach the report:\n"
        + verification.catalog_request(report),
        flush=True,
    )
    return None


def _upload(args, report):
    """Show the report and, once the user agrees, upload it. Returns whether it was uploaded.

    ``--yes`` agrees in advance.
    """
    refused = verification.refusal(report)
    if refused is not None:
        logger.error("%s", refused)
        return False
    try:
        report = _identify_product(args, report)
    except ValueError as exc:
        logger.error("%s", exc)
        return False
    if report is None:
        return False
    print("\nReport to upload:\n" + json.dumps(report, indent=2), flush=True)
    if not args.yes:
        if not sys.stdin.isatty():
            logger.error("Add --yes to upload without being asked.")
            return False
        if input("Upload this report to ModioHub? [y/N] ").strip().lower() not in (
            "y",
            "yes",
        ):
            print("Not uploaded.", flush=True)
            return False
    try:
        _ensure_login()
        verification.upload_report(report, timeout=args.timeout)
    except (ValueError, login.LoginError, OSError) as exc:
        logger.error("%s", exc)
        return False
    print(
        "Uploaded. Thank you: ModioHub received the result of each point in the report.",
        flush=True,
    )
    return True


def _request_exit():
    if logger:
        logger.info(f"Exiting {sys.argv[0]}")
    set_threading_event()


def _signal_handler(signal_number, frame):
    # Python runs the handler between two bytecodes of the main thread, which may hold
    # the exit event's internal (non-reentrant) lock inside delay_thread(); setting the
    # event here would then wait for that lock forever. Another thread sets it as soon
    # as the main thread lets the lock go.
    thread = threading.Thread(target=_request_exit, name="modpoll-exit", daemon=True)
    thread.start()
    return thread


def setup_logging(level, format):
    logging.basicConfig(level=level, format=format)


def app(name="modpoll"):
    if sys.argv[1:2] in (["login"], ["logout"]):
        sys.exit(login.command(sys.argv[1:]))
    mqtt_handler = None
    modbus_handlers = []

    signal.signal(signal.SIGINT, _signal_handler)
    signal.signal(signal.SIGTERM, _signal_handler)

    # parse args
    args = get_parser().parse_args()
    if args.mqtt_pass is None:
        args.mqtt_pass = os.environ.get("MODPOLL_MQTT_PASSWORD") or None

    print(
        f"\nModpoll v{__version__} - A New Command-line Tool for Modbus and MQTT\n",
        flush=True,
    )

    # get logger
    setup_logging(args.loglevel, LOG_SIMPLE)
    global logger
    logger = logging.getLogger(__name__)

    try:
        verification.validate_args(args)
        if args.allow_write and not args.mqtt_host:
            raise ValueError("--allow-write needs --mqtt-host")
    except ValueError as exc:
        logger.error("%s", exc)
        sys.exit(2)

    if args.upload is not None and args.report is None:
        sys.exit(0 if _upload_saved(args) else 1)

    # setup mqtt
    if not args.mqtt_host:
        logger.info("No MQTT host specified, skip MQTT setup.")
    else:
        logger.info(f"Setup MQTT connection to {args.mqtt_host}:{args.mqtt_port}")
        try:
            mqtt_handler = MqttHandler(
                "MqttHandler",
                args.mqtt_host,
                args.mqtt_port,
                args.mqtt_user,
                args.mqtt_pass,
                args.mqtt_clientid,
                args.mqtt_qos,
                subscribe_topics=[args.mqtt_subscribe_topic_pattern],
                use_tls=args.mqtt_use_tls,
                tls_version=args.mqtt_tls_version,
                cacerts=args.mqtt_cacerts,
                insecure=args.mqtt_insecure,
                mqtt_version=args.mqtt_version,
                log_level=args.loglevel,
                allow_write=args.allow_write,
            )
            if mqtt_handler.setup() and mqtt_handler.connect():
                logger.info("Connected to MQTT broker.")
            else:
                logger.error("Failed to connect with MQTT broker, exiting...")
                try:
                    mqtt_handler.close()
                except Exception as close_err:
                    logger.debug(
                        f"Ignoring MQTT close error after failed connect: {close_err}"
                    )
                sys.exit(1)
        except Exception as e:
            logger.error(f"Error setting up MQTT input: {e}, exiting...")
            if mqtt_handler:
                try:
                    mqtt_handler.close()
                except Exception as close_err:
                    logger.debug(
                        f"Ignoring MQTT close error after setup exception: {close_err}"
                    )
            sys.exit(1)

    try:
        # setup modbus tasks
        try:
            verification.resolve_models(args)
            modbus_handlers = setup_modbus_handlers(args, mqtt_handler)
            if args.verify and modbus_handlers:
                verification.restrict_read(modbus_handlers[0], args, sys.argv[1:])
        except (ValueError, AcquisitionError) as exc:
            # A mistake in the command line or model is reported, not a stack.
            logger.error("%s", exc)
            logger.debug("Configuration error details", exc_info=True)
            sys.exit(2)
        conflicts = (
            snapshot_timestamp_conflicts(modbus_handlers or [])
            if args.export and args.timestamp
            else []
        )
        if conflicts:
            logger.error(
                "--timestamp would overwrite the point named timestamp in the "
                f"snapshot of {', '.join(conflicts)}; drop --timestamp. Exiting..."
            )
            sys.exit(1)
        if modbus_handlers:
            logger.info(f"Loaded {len(modbus_handlers)} Modbus config(s).")
            _log_write_mode(args.allow_write, modbus_handlers)
            delay_thread(args.delay)
        else:
            logger.error("No Modbus config(s) defined. Exiting...")
            sys.exit(1)

        # main loop
        last_check = None
        last_diag = None
        cycle_success = True
        while not on_threading_event():
            now = get_utc_time()
            monotonic_now = time.monotonic()
            # Use a monotonic clock for scheduling; timestamps remain UTC.
            if last_check is None or monotonic_now >= last_check + args.rate:
                if last_check is None:
                    elapsed = args.rate
                else:
                    elapsed = round(monotonic_now - last_check, 6)
                last_check = monotonic_now
                logger.info(
                    f" === Modpoll is polling at rate:{args.rate}s, actual:{elapsed}s ==="
                )
                for modbus_handler in modbus_handlers:
                    modbus_handler.poll()
                    if args.once:
                        cycle_success = cycle_success and all(
                            device.pollSuccess
                            for device in modbus_handler.get_device_list()
                        )
                    if on_threading_event():
                        break
                    if args.mqtt_host:
                        if args.timestamp:
                            modbus_handler.publish_data(timestamp=now)
                        else:
                            modbus_handler.publish_data()
                if args.export and not on_threading_event():
                    export_success = export_modbus_handlers(
                        modbus_handlers,
                        args.export,
                        timestamp=now if args.timestamp else None,
                    )
                    cycle_success = export_success and cycle_success
                if args.verify and not on_threading_event():
                    cycle_success = (
                        _finish_report(args, modbus_handlers[0]) and cycle_success
                    )
            if args.diagnostics_rate > 0 and (
                last_diag is None or monotonic_now >= last_diag + args.diagnostics_rate
            ):
                last_diag = monotonic_now
                for modbus_handler in modbus_handlers:
                    modbus_handler.publish_diagnostics()
            if on_threading_event():
                break
            # Check if receive mqtt request
            if mqtt_handler:
                topic, payload, retained = mqtt_handler.receive()
                if topic and payload is not None:
                    process_mqtt_command(
                        topic,
                        payload,
                        retained,
                        args.mqtt_subscribe_topic_pattern,
                        modbus_handlers,
                    )
            if args.once:
                set_threading_event()
                if not cycle_success:
                    raise SystemExit(1)
                break

            delay_thread(0.01)

    finally:
        for modbus_handler in modbus_handlers:
            try:
                modbus_handler.close()
            except Exception:
                logger.exception("Failed to close Modbus handler")
        if mqtt_handler:
            try:
                mqtt_handler.close()
            except Exception:
                logger.exception("Failed to close MQTT handler")


if __name__ == "__main__":
    app()
