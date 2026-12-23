# Executable configuration contract 1.0

This contract says what modpoll-wot promises, what is experimental and what an upgrade requires. modpoll-wot
executes only Thing Models and Thing Descriptions of profile 1.0: they declare `"modpoll:version": "1.0"` and bind
the `modpoll` prefix in `@context` to the address in the [migration table](#080a1). Other versions, and
documents without one, are rejected by model loading, instantiation, export and executable validation.
Standard-only TM/TD schema validation is separate and does not promise execution. [profile.md](profile.md)
describes the mappings and the API.

The version `1.0` names the format, not the package. It stays `1.0` when a minor version adds an optional field; an
incompatible format gets a new number.

## What is promised

modpoll-wot promises only two things for the long term, from its version 1.0.0 on: the **Thing Model format** (the
executable profile) and the **fingerprints** `pf1` and `mf1`. **Until 1.0.0 there are only previews: any preview may
change anything.**

| | Stable from 1.0.0 | Experimental |
| --- | --- | --- |
| Contract | Profile, fingerprints and their shared vectors | Verification reports; simulation data; credentials file and Workspace references; the `node-wot` export target; the command line; in the catalog, the file format of the common readings and of verification records |
| Python names | `__version__`, `MAX_BYTES`, `load_document`, `load_model`, `loads_model`, `parse_model`, `parse_parameters`, `instantiate`, `export_td` (target project only), `validate_standard`, `parse_acquisition`, `type_width`, `Model`, `Group`, `Member`, `AcquisitionError`, `ModelValidationError`, `point_fingerprints`, `model_fingerprint` | `PROFILE_VERSION`, `NAMESPACE`, `reading_tags`, `ReadingTag`, `identity_constants`, `identity_result`, `validate_report`, `check_report`, `ReportCheck`, `REPORT_VERSION`, `ReportError`, `SimulationData`, `load_simulation_data`, `exact_raw`, `exact_value`, `scaled_raw`, `scaled_value`, `DataError`, `Session`, `Reference`, `REFERENCE_PREFIX`, `CredentialError`, `parse_reference`, `active_server`, `load_session`, `save_session`, `forget_session`, `server_url`, `project_point_table` |

Everything that is not in the stable column is **experimental**: it may change in any minor version, and each change
is listed in the release notes. Signing in, uploading and `modiohub:` references are experimental. Parts become stable one by one, each by its own decision. The catalog makes its own
promise for product IDs and the names of common readings.

### What the promise means

- Every 1.x version accepts a Thing Model that 1.0.0 accepts and reads the same values from it.
- A fingerprint, once computed for an accepted document, never changes.
- A later major version either reads the Thing Models of the stable version directly or comes with a tool that
  converts them automatically.
- **Allowed in a minor version:** a new optional field, raw type or codec. An older version refuses a document that
  uses it and names the field.
- **Needs a major version:** refusing a document that was accepted, reading a value differently, removing or renaming
  a field or a stable Python name, and a new required field.
- **Exception,** listed in the release notes: a document or value that was handled against this contract may be
  corrected.

### Authority

This contract and the [shared vectors](#shared-vectors-for-other-implementations) are authoritative. Where the loader
differs from them, the loader is wrong. The contract is this document together with the parts of
[profile.md](profile.md) about the format and the fingerprints; what the profile marks as experimental is not part of
it.

The Modbus binding is still a draft at the W3C. This contract refers to the copy bundled with the package, next to the
bundled TD and TM 1.1 schemas; [their sources](https://github.com/top-maker/modpoll/blob/v2/packages/modpoll-wot/modpoll_wot/schemas/SOURCES.md)
are recorded. A change upstream has no effect until the contract adopts it.

## Previews, stable releases and support

There are two kinds of release: previews, numbered such as `0.7.0a4` and installed only when a preview is asked for,
and stable releases. During previews the format may change. There is no waiting period; the maintainer decides when
the stable versions are released, once these conditions hold:

1. The known format changes are in: [`modpoll:valueOffset`](profile.md#value-offset).
2. The Python and the JavaScript implementation pass all [shared vectors](#shared-vectors-for-other-implementations).
3. The three [trial Thing Models](https://github.com/top-maker/modpoll/tree/v2/packages/modpoll-wot/tests/fixtures/trial)
   are still expressed in this format, and each point left out names the optional extension that can express it.
4. `check:full` passes on the commit to be released, and no reading error of 2.x is known: no open
   [issue with the label `bug`](https://github.com/top-maker/modpoll/issues?q=is%3Aissue+is%3Aopen+label%3Abug)
   describes one. Every open `bug` issue counts, unless the maintainer excepts it with a reason in the
   [list of exceptions](https://github.com/top-maker/modpoll/blob/v2/.github/known-reading-error-exceptions.json).

In a checkout of the repository, `mise run release:conditions` prints each condition with its result.

Successful readings of real devices are not a condition. The verification records of the public catalog state them for
each product.

modpoll-wot 1.0.0, modpoll 2.0.0 and modsim 2.0.0 are released together. Compared with the last preview, only version
numbers and documents change.

Afterwards a minor version only adds optional parts. An incompatible change needs a new major version, which reads the
older Thing Models or comes with a converter. After a new major version is released as stable, the previous one,
modpoll 1.x included, gets fixes for wrong readings and security problems for 6 more months, and nothing else.

## What changed and what you must do

### After 0.8.0a1

| What changed | What you must do |
| --- | --- |
| New optional field [`modpoll:valueOffset`](profile.md#value-offset): a constant added after the multiplier. Earlier versions refuse a document that uses it | Nothing. Existing values and fingerprints stay the same |
| Python: `Member.value_offset` and the point table field `value_offset` are new, and `scaled_raw` takes an optional offset | Pass the offset wherever you pass the multiplier. `Member.offset` still is the register offset |
| [Conditions for the stable versions](#previews-stable-releases-and-support): no waiting period and no reading of real devices any more | Nothing |

### 0.8.0a1

Compared with modpoll-wot 0.7.0a4. Releases built on 0.7.0a4 refuse profile 1.0, so update your documents together
with modpoll-wot, modpoll and modsim. After the changes, check each document with
`modpoll-wot validate FILE --profile`; a refusal names the first problem, so repeat until it passes.

| What changed | What you must do |
| --- | --- |
| Profile identifier: `0.2` is now `1.0` | Write `"modpoll:version": "1.0"` |
| Namespace of the `modpoll` prefix | In `@context`, replace `https://top-maker.github.io/modpoll/vocab/wot-modbus#` by `https://w3id.org/modpoll/vocab#` |
| The codecs `bool`, `bool8` and `bool16` are removed | Replace each such property by one point per item that you need: `"type": "boolean"`, and a Form with the same address, `"modv:type": "xsd:unsignedShort"`, `"modv:quantity": 1`, `modpoll:bit` and no `modpoll:codec`. Keep its access flags, and leave `modv:mostSignificantByte` out. In ascending order, items 0–7 are bits 8–15 of the first register (item 0 is bit 8), and items 8–15 of `bool16` are its bits 0–7 (item 8 is bit 0). The second register of a `bool16` held no items. In the read block, list the new names in place of the old one. See [bits of a register](profile.md#bits-of-a-register) |
| So the output and the fingerprints of those points differ | Each item is now a value of its own, not an entry of an array: adapt what reads the output, and rewrite simulation data for the old property. The new points and the model have new fingerprints |
| Unknown `modpoll:` and `modv:` fields are refused everywhere, also inside nested objects such as `items` or a security definition, where some were ignored before | Delete the field that the message names. Keep a remark in [`modpoll:info`](profile.md#remarks) in the root; nothing that affects a reading belongs there |
| A value of `@type` that starts with `modpoll:` must be a [reading tag](profile.md#reading-tags) on a property | Delete any other such value |
| An import with `tm:ref` is refused; before, it was ignored | Copy the fields of the imported definition to the place of `tm:ref` and delete `tm:ref`; the message names the place. Compare the values: the imported fields had no effect until now |
| Every security definition must have the scheme `nosec`, also one that `security` does not name | Delete the other definitions; they had no effect |
| A property name has at most 128 characters | Shorten longer names, in `properties` and in the read block. The fingerprints stay the same |
| [Multiplier](profile.md#multiplier): at most 15 significant digits; zero or a magnitude from 1e-30 to 1e30; a JSON number at most 2^53 − 1 | Write a larger JSON number as a decimal string. Round a value with more digits; that changes the fingerprint. A magnitude outside the range is no longer supported |
| Only [report schema 6](profile.md#verification-reports) is accepted; reports of schemas 3 to 5 are refused | Read the device again, with `modpoll --config THING-MODEL --tcp HOST --report report.json` or your serial options. A receiving service that knows only schema 5 refuses the new report; modpoll keeps the file |
| `modpoll --report` reads chosen points, not the whole model: the tagged and identity points, or else all of at most 32 readable points | For a larger model without tags, name up to 32 points with `--points NAME,...`. Points that were not chosen affect neither the report nor the exit code |
| `--export` is refused with `--report` when a block is left out | Export in a run without `--report` |
| `--confirm all` and `--reject all` are removed, and modpoll no longer asks one question about all values | Name each point you compared with the device: `--confirm NAME ...` and `--reject NAME ...`, or answer the two questions on a terminal |
| Python: `Group` has no `byte_order`; it was always `BE_BE` | Use `Member.byte_order`, which every point has |
| Python: the profile version is `1.0`; `validate_report` accepts only schema 6, which has 1 to 32 points and a `const` on each identity point that was read | Compare with `PROFILE_VERSION`, not with a literal; write reports as schema 6 |

If none of the other rows applies to a document, the two identifiers are the only change, and its point and model
fingerprints stay the same. CSV configurations of modpoll are not affected. Reading tags, `modpoll:info` and
`check_report` are new and need no action.

## Shared vectors for other implementations

An implementation in another language proves that it follows this contract with these files, all in
[tests/fixtures](https://github.com/top-maker/modpoll/tree/v2/packages/modpoll-wot/tests/fixtures):

| File | What an implementation must do |
| --- | --- |
| `modsim.fingerprints.json`, `conformance.fingerprints.json`, `edge-cases.fingerprints.json` | Load the Thing Model that `model` names. For each entry of `points`, build the same [canonical text and fingerprint](profile.md#point-and-model-fingerprints); `null` means the point has none. Compute the model fingerprint in `fingerprint` |
| `modsim.tm.json`, `conformance.tm.json`, `edge-cases.tm.json` | The Thing Models of the three files above. Read the numbers of `edge-cases.tm.json` from its text |
| `conformance.rejections.json` | Accept `conformance.tm.json`, and refuse it after each `patch`. Where a vector has `field`, name that field and its place. See [rejection vectors](profile.md#rejection-vectors) |
| `conformance.acceptances.json` | Accept each patched `conformance.tm.json` with the stated fingerprints and reading tags. See [acceptance vectors](profile.md#acceptance-vectors) |
| `value-offset.values.json` | Calculate the result of each raw value. See [raw values and results](profile.md#raw-values-and-results) |

From a checkout of the repository, `mise run wot:test` runs the Python implementation against all of them.
[tests/js-checker](https://github.com/top-maker/modpoll/tree/v2/packages/modpoll-wot/tests/js-checker) is a second
implementation in JavaScript, written from this contract, [profile.md](profile.md) and the schemas. `mise run wot:js`
runs it with Node.js alone and leaves out the vectors of the rule `schema`; `mise run wot:js-schemas` also checks the
JSON Schemas and passes every vector. It is a test of this repository, not a published package.

## Earlier versions

A document of profile 0.1 needs more than new identifiers: move the decoding metadata of members into property Forms,
keep request boundaries and holes, convert bit-table member offsets to physical addresses, and take the Unit ID from
the Forms or instance arguments. Then apply the table above and compare known values. There is no implicit conversion.

| Version | Change |
| --- | --- |
| 0.7.0a4 | [Rejection vectors](profile.md#rejection-vectors) |
| 0.7.0a2 | Report schema 5 with [identity results](profile.md#identity-points) |
| 0.7.0a1 | Typed Python interface; reports require calendar dates |
| 0.6.0a1 | Report schema 4: `product` is optional |
| 0.5.0a1 | Shared [credentials file and Workspace references](profile.md#tool-sessions-and-workspace-references) |
| 0.4.0a1 | [Simulation data](profile.md#simulation-data); report schema 3 |
| 0.3.0a3 | `modpoll:audit` and `AuditPlan` removed: a document that declares it is refused. Fingerprints unchanged |
| 0.3.0a2 | Report schema 2; an empty title is refused |
| 0.3.0a1 | [Fingerprints](profile.md#point-and-model-fingerprints) and verification reports. The audit publication API and the device metadata records are removed; the records belong to [Open Modbus Catalog](https://github.com/top-maker/open-modbus-catalog) |
