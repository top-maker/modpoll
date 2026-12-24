# Modpoll 2.0.0a17 preview

Modpoll 2.0.0a17 pins modpoll-wot 0.8.0a2. **Commands and scripts that write to devices through MQTT need a change.**
Coming from 2.0.0a15 or older, also read the notes of 2.0.0a16 below: Thing Models need changes, those of the Open Modbus
Catalog included.

- **Incompatible: modpoll no longer writes to a device unless you add `--allow-write`** (it needs `--mqtt-host`). It then
  performs an MQTT write command only when the command stays inside points declared writable: change `r` to `rw` in a CSV
  configuration, or remove `readOnly: true` in a Thing Model. A command for a part of a point, or for a register of which
  only some bits are writable, is refused. See
  [Writing through MQTT](https://top-maker.github.io/modpoll/v2/guide/migrate-from-v1-csv.html#writing-through-mqtt).
- Without `--allow-write`, modpoll also removes the subscription that a session kept by the broker still holds, and discards
  what arrives. With it, modpoll subscribes on every connection, also when the broker kept the session.
- modpoll no longer logs the payload of write commands. At `--loglevel DEBUG` the Modbus library still logs the frames of
  the writes that are performed.
- Thing Models can state a constant that is added after the multiplier: `modpoll:valueOffset`. The first versions that
  read it are modpoll 2.0.0a17, modsim 2.0.0a19 and modpoll-wot 0.8.0a2; older ones refuse a document that uses it.
- `--report` no longer asks to send the report anywhere and does not contact a server.
- The MQTT password can be given in the environment variable `MODPOLL_MQTT_PASSWORD`; `--mqtt-pass` takes precedence.
- The help marks `--report`, `--points`, `--confirm` and `--reject` as experimental and no longer names the
  `--device` option, which does not exist.

## Modpoll 2.0.0a16 preview

Modpoll 2.0.0a16 pins modpoll-wot 0.8.0a1, which defines profile 1.0 of the Thing Model format. **Documents and scripts need
changes.**

**Known gap:** the Thing Models that [Open Modbus Catalog](https://github.com/top-maker/open-modbus-catalog) has now
still carry the identifiers of profile 0.2, so this preview refuses them until the catalog publishes its changed ones. Until
then, make the two replacements below in a copy, or stay on 2.0.0a15.

### Thing Models

Every Thing Model and Thing Description needs two new identifiers:

- `"modpoll:version": "1.0"` instead of `"0.2"`;
- in `@context`, `"modpoll": "https://w3id.org/modpoll/vocab#"` instead of the old address.

An old document is refused with a message that names both. Fingerprints stay the same. Documents with the codecs
`bool`, `bool8` or `bool16`, unknown `modpoll:` fields, `tm:ref` imports, a security scheme other than `nosec`, or a multiplier of more than
15 significant digits need more changes: see [What changed and what you must do](https://github.com/top-maker/modpoll/blob/modpoll-wot-v0.8.0a1/packages/modpoll-wot/CONTRACT.md#what-changed-and-what-you-must-do).
CSV configurations are not affected.

### Verification reports

- `--report` no longer reads the whole model. It reads the points with a reading tag (of numbered channels only the
  lowest) and the identity points; in a model without tags all points, if there are at most 32. Name the points
  yourself with the new `--points NAME,...`, for example in a larger model without tags.
- Only the blocks that hold a chosen point are read. The output says which channels were not verified and what a report
  does not prove. `--report` with `--export` is refused when a block is left out.
- `--confirm all` is removed. Confirm each point that you compared with the device: `--confirm NAME ...`. On a terminal,
  modpoll lists the values and asks which agreed and which were wrong; an empty answer changes nothing.
- The report has schema 6.

## Modpoll 2.0.0a15 preview

Modpoll 2.0.0a15 pins modpoll-wot 0.7.0a4, which publishes the rejection vectors for other implementations of the
Thing Model rules (`conformance.rejections.json`, with no change to the package code).

- Every request to ModioHub and every `--config` link identifies the tool as
  `modpoll/<version> (+https://github.com/top-maker/modpoll)`.

## Modpoll 2.0.0a14 preview

Modpoll 2.0.0a14 pins modpoll-wot 0.7.0a3 and moves its documentation to the shared site for modpoll, modsim
and modpoll-wot at <https://top-maker.github.io/modpoll/v2/>. Nothing else changes.

## Modpoll 2.0.0a13 preview

Modpoll 2.0.0a13 pins modpoll-wot 0.7.0a2 and writes verification report schema 5:

- A failed read lists each failed group as the device answered it (data table, addresses, exception code and
  its Modbus name, or no response), each point whose answer could not be decoded, and the groups not tried.
  modpoll does not guess why and does not change the configuration.
- Points whose DataSchema declares `const` are compared with the value read; the report records `match` or
  `mismatch`, never the value.
- The signal handler no longer waits for the exit event's lock, so Ctrl-C cannot deadlock a run.

# Modpoll 2.0.0a12 preview

Modpoll 2.0.0a12 pins modpoll-wot 0.7.0a1:

- Modbus RTU works without extras: pyserial is now a regular dependency, so `uvx modpoll --rtu ...` and
  `uv tool install modpoll` read serial devices. `modpoll[serial]` still installs, as an empty extra.
- A verification report whose date is not on the calendar (such as `2026-02-31`) is rejected.
- modpoll reaches modpoll-wot through its public top-level interface only.

# Modpoll 2.0.0a11 preview

Modpoll 2.0.0a11 pins modpoll-wot 0.6.0a3 and is the first release after modsim and modpoll-wot joined this
repository as one workspace (`packages/`). It changes nothing in modpoll. Release tags are now `modpoll-v<version>`.

# Modpoll 2.0.0a10 preview

Modpoll 2.0.0a10 keeps modpoll-wot 0.6.0a2:

- A one-shot run (`--once`, `--report`) stops at the first group a device does not answer and reports the
  remaining groups as not read, instead of waiting for a timeout on every group.
- Modsim 2.0.0a12 listens on port 5020 by default: read a local simulator with `--tcp 127.0.0.1 --tcp-port 5020`.
  It can also simulate Modbus RTU on a virtual serial port (`modsim --serial pty`), which prints the
  `modpoll --serial ...` command to read it.

# Modpoll 2.0.0a9 preview

- Modpoll 2.0.0a9 pins modpoll-wot 0.6.0a2. `--report` without a file name asks where to save the report and whether the
  values look right; the default name is `report-<date>.json`.

# Modpoll 2.0.0a8 preview

The verification flags move back onto the normal read and the report drops the
product (modpoll-wot 0.6.0a1, report schema 4):

- `--report` on a normal read verifies a Thing Model on real hardware: every point read once, read-only and
  without retries; the verification report (schema 4) holds no address, Unit ID, serial number or value.
  Bare `--report` asks where to save and whether the values look right.
- The `verify` subcommand and `--product` are gone: ModioHub resolves the product from the model
  fingerprint (identical for a Thing Model, its Thing Description exports and unmodified forks).

## Modpoll 2.0.0a7 preview

Modpoll 2.0.0a7 pins modpoll-wot 0.5.0a1 and connects to ModioHub:

- `--device <manufacturer>/<model>[@commit]` reads the baseline Thing Model of a catalog product.
- `--full-read` reads every point once, read-only and without retries; `--report FILE` writes the
  verification report (schema 3), which holds no address, Unit ID, serial number or value.

## Modpoll 2.0.0a6 preview

Modpoll 2.0.0a6 pins modpoll-wot 0.4.0a1, which defines simulation data. A
`--export` snapshot is simulation data as it stands, so modsim 2.0.0a8 can
replay a device read once, on your computer:

```sh
modpoll --once --config device.tm.json --tcp DEVICE_HOST --export snapshot.json
modsim --config device.tm.json --data snapshot.json
```

The snapshot format is unchanged. Snapshots hold readings of a real device;
keep them on your computer. With `--export` and `--timestamp`, a device that
has a point named `timestamp` now stops modpoll at startup instead of having
that point overwritten. The bundled `modpoll-wot validate --kind data` checks
a snapshot or a data document. Verification report schema 3 replaces schema 2.

## Modpoll 2.0.0a5 preview

Modpoll 2.0.0a5 removes `--audit` and pins modpoll-wot 0.3.0a3, which removes
the `modpoll:audit` plan. Thing Models are fully open, and a full read executes
the whole `modpoll:acquisition` plan, so TM authors only write acquisition
groups. A TM that still declares `modpoll:audit` is rejected as an unsupported
root project extension; delete the key. Read a device once with:

```sh
modpoll --once --config device.tm.json --tcp DEVICE_HOST --unit-id 1
```

Verification report generation over a full read is planned separately.

## Modpoll 2.0.0a4 preview

Modpoll 2.0.0a4 follows the ModioHub glossary: a decoded value is a point.
The terminal table's first column header changes from `Reference` to `Point`,
and warnings, log messages, CLI help and documentation say point. Scripts that
parse the table header need updating. Legacy CSV `ref` rows, JSON and MQTT
payloads are unchanged.

Modpoll 2.0.0a4 pins modpoll-wot 0.3.0a2, now released from its standalone
repository. The bundled `modpoll-wot` command adds `fingerprint`, which prints
model and point fingerprints, and `validate-report`, which checks a hardware
verification report. Model loading and audit behavior are unchanged from
2.0.0a3; `--audit` still needs a TM with a `modpoll:audit` plan.

## Modpoll 2.0.0a3 preview

Container users can select `topmaker/modpoll:2.0.0a3-r1` for the packaging
correction. It runs the same application version.

### Local audit

Modpoll 2.0.0a3 pins modpoll-wot 0.2.0a4. Run a single read-only sampling pass:

```sh
modpoll --audit --config device.audit.tm.json --tcp DEVICE_HOST --unit-id 1
modpoll --audit --config device.audit.tm.json --serial SERIAL_PORT --serial-baud 9600 --unit-id 1
```

Install the serial extra for RTU. Use the device's actual serial settings and
Unit ID. Audit reads at most 16 selected properties, with no Modbus retries
and at most five seconds of response timeout per point. Its JSON report
separates identity and status, preserves per-point results, and exits nonzero
on failure. A successful identity sample reports device values for inspection.
A malformed plan is rejected before contacting the device.

### Previous preview

Published shared interpreter 0.2.0a3 and current development source execute only
profile 0.2 and reject profile 0.1. The application release snapshot below keeps
its original dependencies and behavior; publishing the shared schema does not
republish the application.

Modpoll 2.0.0a2 is a functional preview using WoT TM/TD 1.1 profile 0.2 as its canonical configuration model. Existing polling blocks, CLI/JSON/MQTT output and raw address commands are retained. No platform service or device library is required.

Install explicitly: `uv tool install --prerelease allow "modpoll[serial]==2.0.0a2"`. The immutable published application pins `modpoll-wot==0.2.0a1`; the current
development manifest pins a2. Do not infer published dependencies from the working tree. Docker: `topmaker/modpoll:2.0.0a2` (amd64/arm64); stable `latest` remains unchanged. Existing CSV users can keep `modpoll<2`.

Documentation: [1.x](https://top-maker.github.io/modpoll/1.x/), [2.x preview](https://top-maker.github.io/modpoll/v2/), [CSV migration and AI prompt](https://top-maker.github.io/modpoll/v2/csv-migration.html), [compatibility matrix](https://top-maker.github.io/modpoll/v2/v1-compatibility.html). Profile 0.2 is a project extension over the W3C draft Modbus vocabulary, not a new W3C standard. That published release also reads profile 0.1; current development source no longer does.

Acceptance includes 37 known simulator properties, exact block requests, independent byte/word vectors, UDP, POSIX virtual RTU/ASCII, MQTT 3.1.1/5.0, QoS0/1/2, TLS, command readback and failure recovery. Release acceptance additionally installs the published package in an environment without application sources.

Intentional fixes include all same-address aliases, short-response validity, failed one-shot exit status and bounded MQTT shutdown. CSV has no runtime fallback; migrate and validate files explicitly. The shared interpreter currently executes no Modbus requests and supports only the documented Modbus subset; no inheritance/actions/general JSON-LD runtime or property-based inverse writes are added.

Tested software matrix: Linux/Python 3.10–3.12. Automated serial tests use virtual terminals; the maintainer additionally confirmed Eastron physical RS485 polling on 2026-10-28. Windows/macOS serial hardware and other setups require their own validation. TLS retains an existing deprecated TLS-version selector. MQTT QoS does not make device writes idempotent; property access flags do not authorize raw MQTT address writes. Check the release workflow result and attached acceptance reports before deployment.
