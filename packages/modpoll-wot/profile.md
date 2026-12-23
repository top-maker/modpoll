# Executable profile 1.0

modpoll and modsim read Thing Models through `modpoll-wot`, which executes only
profile 1.0; profiles 0.1 and 0.2 must be [migrated](https://github.com/top-maker/modpoll/blob/v2/packages/modpoll-wot/CONTRACT.md) before use. Package,
profile and report schema versions are independent. This is a prerelease
contract: it can still change before the first stable version. The
[contract](https://github.com/top-maker/modpoll/blob/v2/packages/modpoll-wot/CONTRACT.md) says what modpoll-wot
promises from 1.0.0 on. Parts marked *Experimental* here are not part of that promise: they may change in any minor
version.

## Source and instances

Product TM is the maintained source; TD is a generated instance artifact and a
supported input. A single `--config` accepts either format based on content,
independently of filename/URL. Invalid input fails its selected schema without
retrying another kind. A document declares `"modpoll:version": "1.0"`, and its
`@context` binds these fixed vocabulary aliases:

| Prefix | Address |
| --- | --- |
| `modpoll` | `https://w3id.org/modpoll/vocab#` |
| `modv` | `https://www.w3.org/2019/wot/modbus` |
| `xsd` | `http://www.w3.org/2001/XMLSchema#` |

Property DataSchemas hold standard types, access flags, units and constraints.
Forms supply literal PDU addresses, quantities, raw `modv:type`, entities and
byte/word order. Quantity defaults to 1; byte/word order flags default to true.
DataSchema `integer` does not imply a particular raw width. A combined read/write
Form or disjoint operation-specific Forms are accepted when they describe the
same mapping. Duplicate operations or disagreeing mappings fail.

Acquisition only holds explicit physical blocks and property names:

```json
{
  "modv:entity": "HoldingRegister",
  "modv:address": 40000,
  "modv:quantity": 8,
  "modpoll:members": ["counter", "signed", "measurement"]
}
```

This group object is a project extension, even though its fields reuse Modbus
vocabulary. Group order, holes and boundaries are preserved without coalescing
or splitting. Every property belongs to one group; explicit aliases may share
addresses. Decoder metadata and offsets are derived from Forms. Offsets count
words for register tables and physical bits for bit tables. Mixed byte orders
are per member.

TM Forms can omit href. Standard TM placeholders are also supported. CLI binds
host/port/Unit ID; TCP port defaults to 502 and Unit ID to 1 (range 1–254).
Reserved placeholder names are HOST, PORT, UNIT_ID and AUTHORITY (host plus port,
including IPv6 brackets). Named instance flags take precedence over `--param`
values for reserved bindings. Other parameters use `--param NAME=JSON`. A whole
value placeholder preserves its JSON type. Missing, malformed or unused bindings
fail; arbitrary JSON patches and code execution are not supported.

TD declarations are validated before overrides. Standard Form modv:unitID,
when present, must agree with the URI and all other Forms and is updated on
explicit rebinding. Source TM identity is copied as defined by TM derivation;
use an id placeholder and a persistent instance UUID parameter for multiple
devices. The platform owns instance identity; the interpreter does not infer a
physical identity from IP/port or silently create a random ID. Without explicit flags its
endpoint and Unit ID are authoritative. Explicit overrides update all Forms in
the effective TD and cannot hide inconsistent source metadata. Listening wildcard
addresses cannot be exported. Plain IPv6 literals are canonicalized; scoped
IPv6 addresses are currently rejected. Simulators must distinguish listening interfaces
from advertised endpoints. Unbound TM execution supports explicit serial/UDP
connections; concrete TCP TD export requires a TCP endpoint and never invents
RTU/UDP URLs. A bound TCP instance cannot silently become serial/UDP.

## Necessary extensions

| Form field | Meaning |
| --- | --- |
| `modpoll:multiplier` | Number or decimal string, see [multiplier](#multiplier); engineering = raw × multiplier, including zero/negative values |
| `modpoll:valueOffset` | Number or decimal string, see [value offset](#value-offset); engineering = raw × multiplier + offset |
| `modpoll:bit` | Bit 0–15 of raw xsd:unsignedShort; boolean property |
| `modpoll:codec` | float16, with raw xsd:hexBinary |
| `modpoll:byteLength` | Exact UTF-8 capacity when different from the full register span; bytes, not characters |
| `modpoll:bitPacking` | legacy-msb for deliberately packed numeric/string bit-table payloads |

Native Coil/DiscreteInput booleans/boolean arrays use xsd:boolean and physical
counts without an extension. Register boolean scalars use xsd:boolean, quantity 1.
Register strings apply byte/word order to the padded register span before taking
the declared byte capacity. Explicit packed bit codecs retain legacy behavior,
including ignoring word order; they are not portable scalar Modbus mappings.

Property schemas are retained in immutable `Model.properties_json` for consumers.
This does not invent manufacturer ranges, generate simulator state, enforce
business ranges on live samples or add inverse engineering-value writes. No
scheduler, cache or waveform is implied. The features that this profile does not
support are [refused](#unsupported-features), never silently ignored.

### Multiplier

`modpoll:multiplier` is a JSON number or a decimal string such as `"0.1"`, `"-2"` or `"1.5e-3"`. The limits below
make every accepted value the same decimal in every language. They are checked on the digits as written, before any
rounding.

- At most 15 significant digits, not counting leading and trailing zeros: `"0.00123000"` has three.
- Zero, or a magnitude from 1e-30 to 1e30. Both ends are allowed.
- A JSON number has a magnitude of at most 2^53 − 1 (9007199254740991). Write a larger value as a string.

A JSON number stands for the double that a JSON parser returns. Its digits are those of the shortest decimal that
gives the same double, which is what `String(value)` in JavaScript and `repr(value)` in Python write. A string is
never converted to a double for these checks or for a fingerprint.

### Value offset

`modpoll:valueOffset` is a constant that is added after the multiplier: value = raw × multiplier + offset. Without a
multiplier, the multiplier is 1. For a temperature in steps of 0.1 °C where 1000 means 0 °C, write:

```json
"modpoll:multiplier": "0.1",
"modpoll:valueOffset": "-100"
```

The raw value 1200 is then 20.0 °C, and 800 is −20.0 °C.

- The offset is written like the multiplier, with the same [limits](#multiplier). It may be negative.
- It is allowed on Forms of numeric points. It is refused on strings, booleans and single bits, also when it is zero,
  and outside Forms.
- A property of type `integer` needs an integral multiplier and an integral offset.
- The read and the write Form of a property need the same offset. It is compared as a number, and a missing offset
  is zero.
- An offset of zero has no effect, and the point keeps the fingerprint it has without the field.

For an integer raw type the value is calculated exactly in decimal and then converted once: to an integer when the
multiplier and the offset are integral, and otherwise to the nearest double. For a floating-point raw type both steps
use double precision: the raw value times the double of the multiplier, then plus the double of the offset.

`minimum`, `maximum`, `const` and simulation data are values after the offset. Writes to registers stay raw.

A double holds 15 to 17 digits. When a 64-bit integer with a decimal multiplier or offset, or a floating-point
register that is very small next to the offset, needs more digits, several raw values have the same value.
A simulator then serves one of them.

### Bits of a register

Each bit of a register is a point of its own, a `boolean` property with `modpoll:bit`. Bit 0 is the least
significant bit of the register after its byte order is applied.

The codecs `bool`, `bool8` and `bool16` of profile 0.2, which read a register as an array of booleans, are removed.
Replace such a property by one `modpoll:bit` point for each item that you need. In the default byte order:

| Item of the array | Bit of the first register |
| --- | --- |
| 0–7 of `bool`, `bool8` and `bool16` | `modpoll:bit` 8–15 |
| 8–15 of `bool16` | `modpoll:bit` 0–7 |

The second register of `bool16` held no items. The CSV configuration of modpoll keeps its own types of these names.

## Rules of a document

A TM or TD is accepted when it follows the W3C schemas, [acquisition-1.0.json](https://github.com/top-maker/modpoll/blob/v2/packages/modpoll-wot/modpoll_wot/schemas/acquisition-1.0.json)
and the rules of this profile. A document whose `@type` contains `tm:ThingModel` is checked with the TM 1.1 schema.
Every other document is a TD: it is checked with the TD 1.1 and Modbus schemas, and every Form needs an `href`.
The `format` keywords of the schemas are not checked.

- **Document:** `title` is required and not blank. `@context` binds all three aliases above. Every name in
  `security` is in `securityDefinitions`. A text with `{{` and `}}` around a name is a placeholder, which needs a
  value; any other `{{` or `}}` is malformed.
- **Integers:** `modv:address`, `modv:quantity`, `modv:unitID`, `modpoll:bit` and `modpoll:byteLength` are written
  without a fraction or exponent: `1.0` is refused.
- **Form fields:** `href`, `op`, `contentType`, `modv:entity`, `modv:address`, `modv:quantity`, `modv:type`,
  `modv:mostSignificantByte`, `modv:mostSignificantWord`, `modv:unitID` and the `modpoll:` fields of
  [Form extensions](#necessary-extensions). A read block has `modv:entity`, `modv:address`, `modv:quantity` and
  `modpoll:members`.
- **Span:** a Form or block ends at address 65535 or before. `modv:quantity` is at most 125 for a register table
  and 2000 for a bit table. A group holds each of its members completely, in the same table, and every property is
  in exactly one group.
- **`href`:** `modbus+tcp://HOST[:PORT]/UNIT_ID/ADDRESS[?quantity=N]`, with a port from 1 to 65535 and a Unit ID from
  1 to 254. The address and quantity (1 without the query) are those of the Form. All Unit IDs in `href` and
  `modv:unitID` of a document are equal.
- **Operations:** `op` defaults to what the property allows. A property that is not `writeOnly` has exactly one
  read Form, and one that is not `readOnly` exactly one write Form. A Form names no other operation. The tables
  `DiscreteInput` and `InputRegister` need `readOnly: true`.
- **Read and write Form:** both give the same [canonical object](#point-and-model-fingerprints), so defaults and
  `contentType` make no difference. The multiplier is compared as written: `"0.1"`, `"0.10"`, `0.1` and a missing
  multiplier differ from each other. The offset is compared as a number.
- **Types:**

  | `modv:type` | Property `type` | `modv:quantity` |
  | --- | --- | --- |
  | `xsd:short`, `xsd:unsignedShort` | `integer` or `number` | 1 |
  | `xsd:int`, `xsd:unsignedInt` | `integer` or `number` | 2 |
  | `xsd:long`, `xsd:unsignedLong` | `integer` or `number` | 4 |
  | `xsd:float`, `xsd:double` | `number` | 2, 4 |
  | `xsd:hexBinary` with `modpoll:codec: float16` | `number` | 1 |
  | `xsd:string` | `string` | Half of `modpoll:byteLength`, rounded up |
  | `xsd:boolean` | `boolean`; or `array` of boolean `items` in a bit table | 1; or the number of items |
  | `xsd:unsignedShort` with `modpoll:bit` | `boolean` | 1 |

  An `integer` property needs an integral multiplier and offset. A multiplier is allowed on numeric points only.
  In a bit table, a number or string needs `modpoll:bitPacking`, and the quantities above count 16 bits each.
  `modpoll:bit` is for register tables, `modpoll:codec` for `xsd:hexBinary` and `modpoll:byteLength` for strings.
- **`contentType`:** `application/octet-stream`. Parameters are allowed only on an integer or float point without
  multiplier, offset or other `modpoll:` field. `length` is the number of bytes, `signed` is `false` for the
  `xsd:unsigned` types and `true` otherwise, and `byteSeq` follows the byte and word order:

  | `mostSignificantByte`, `mostSignificantWord` | `byteSeq` |
  | --- | --- |
  | true, true | `BIG_ENDIAN` |
  | false, false | `LITTLE_ENDIAN` |
  | false, true | `BIG_ENDIAN_BYTE_SWAP` |
  | true, false | `LITTLE_ENDIAN_BYTE_SWAP` |

## Identity points

An identity point is a readable property whose DataSchema declares `const`: the
value the document gives for this product, such as the manufacturer's name, a
meter code or a module name. Use `const` only for a point that tells this product
from others. Do not use it for a value that many products share, such as a
structure marker or a length: the headers of a SunSpec register map are the same
in every device that has the map, so a match says nothing about the product.
`const` does not contribute to point or model fingerprints: marking an identity
point later keeps every fingerprint valid.

## Unknown fields

An unknown field that could affect a reading is refused, and the message gives its place as a JSON Pointer,
such as `/properties/power/forms/0/modpoll:scale: unsupported field`.

| Where | What is accepted |
| --- | --- |
| A Form or a read block | Only the fields of this profile, with or without a prefix |
| The root | `modpoll:version`, `modpoll:acquisition` and `modpoll:info`; no other `modpoll:` and no `modv:` field |
| Anywhere else, at any depth, such as a property, its `items` or a security definition | No `modpoll:` or `modv:` field |

Any other field outside Forms and read blocks is accepted when the W3C schemas accept it, and never affects a
reading. The exceptions are the [unsupported features](#unsupported-features). The content of
[`modpoll:info`](#remarks) is not checked. The keys directly inside `properties`, `securityDefinitions`, `schemaDefinitions` and `uriVariables`
are names, not fields, so any prefix is allowed there. This also holds for a `properties` object deeper in the document. A property name has 1 to 128 characters, counted as
Unicode code points. JavaScript's `length` counts UTF-16 units instead; use `[...name].length` there.

### Unsupported features

A document that uses one of these features is refused. The last column names the rule of the
[rejection vectors](#rejection-vectors) that shows it; every field here has at least one vector.

| Feature | Fields | Rule |
| --- | --- | --- |
| Operations, links and defaults of the whole document, when not empty | `actions`, `events`, `links`, `forms`, `uriVariables`, `base` in the root | `root-feature` |
| Optional members and inheritance, when not empty | `tm:optional`, `tm:extends` in the root | `root-feature` |
| Imports | `tm:ref` at any depth | `import` |
| Security other than `nosec`, also in a definition that nothing uses | `securityDefinitions` | `security-scheme` |
| Polling time and timeout of a Form | `modv:pollingTime`, `modv:timeout` | `unknown-field` |
| Names [reserved](#reserved-keys) for later versions of the format | `modpoll:multiplierRegister`, `modpoll:invalidValues` | `reserved-field` |

## Remarks

`modpoll:info` is the one place for remarks. It is an optional object in the root of a TM or TD. Remarks on a
point are kept under its name:

```json
"modpoll:info": {
  "source": "Communication manual V1.2",
  "power": {"note": "Updated once per second"}
}
```

**Nothing that affects a reading, an address, writing or safety may be put there.** Such information needs a
field of the format, because every tool may ignore this object.

Its content is not interpreted: every key and every JSON value is accepted, placeholders in it stay as they are
and do not count as a use of a parameter, and nothing in it causes a warning. It does not contribute to
fingerprints, and the `project` export copies it unchanged. It holds at most 16 KiB (16384 bytes) as compact
UTF-8 JSON: no whitespace between tokens, and characters written as themselves unless JSON requires an escape.
Languages can write the same number differently (`1e16`), so stay clear of the limit when remarks hold numbers.

The checks of the whole document come first and also apply inside this object: valid JSON without duplicate
keys, no number outside the range of a double (about ±1.8e308), at most 64 levels of nesting, and at most 1 MiB.

## Reading tags

A common reading is a value that a catalog defines for a category of devices, such as the voltage between L1 and
neutral. A tag in the standard field `@type` of a property marks the point that holds it:

```json
"@type": "modpoll:reading/voltage/l1-n"
```

- `modpoll:reading/` is followed by the name of the reading: 1 to 8 parts separated by `/`, at most 128
  characters including the separators. Each part has lower-case letters `a`–`z` and digits, with single hyphens inside.
- When the last part ends with a hyphen and digits, the digits are a channel number: `pv-voltage/mppt-3`. It is a
  whole number from 0 to 999999 without leading zeros. Readings that differ only in this number form a group.
  A name without a number, such as `current/l1`, stands alone.
- A property has at most one such tag, and a model uses each reading at most once.
- Any other `@type` value that starts with `modpoll:` is refused, and so is a tag anywhere but on a property. Values
  of other vocabularies are allowed next to a tag.

This package checks only the form of a tag; the catalog owns the lists of readings. Tags do not contribute to
fingerprints.

*Experimental:* the Python helpers. `reading_tags(model)` accepts a TM or TD, as a parsed document or exact bytes, and returns
`{property: ReadingTag}` for the readable points that have a tag. A `ReadingTag` has the whole name as `reading`,
and for a numbered reading the name without the number as `group` and the number as `channel`; both are `None` otherwise.

## API and CLI

The command line is experimental. The [contract](https://github.com/top-maker/modpoll/blob/v2/packages/modpoll-wot/CONTRACT.md) lists which Python names are stable and which are experimental.

```python
from modpoll_wot import load_model, instantiate, export_td
model = load_model("meter.tm.json", host="127.0.0.1", port=5020, unit_id=7)
model, effective = instantiate(document, host="127.0.0.1", unit_id=7)
td = export_td(document, host="127.0.0.1", target="project")
```

No input is mutated, no connection opened, and execution needs no temporary TD.
Without an endpoint instantiate's second result is a partial description; only
export_td promises a complete TD. Exports pass bundled TD 1.1, the pinned official
Modbus schema and project cross-field checks offline. See schemas/SOURCES.md.

From a checkout of this repository (use `modpoll-wot` directly with an installed wheel):

```sh
uv run modpoll-wot export tests/fixtures/modsim.tm.json --host 127.0.0.1 \
  --port 5020 --unit-id 7 -o /tmp/modsim-instance.td.json
uv run modpoll-wot validate /tmp/modsim-instance.td.json --profile
```

Existing output files are never overwritten. The shared package supplies models/metadata, not a
Modbus client/server, scheduler or MQTT service.

## Shared TD and binary media parameters

Project TDs may retain acquisition metadata when consumed by third-party tools.
node-wot 0.9.2 preserves unknown project fields without executing them; removing
those fields is not a prerequisite for consumption. Prefer one generated TD per
TM, shared by project tools and external Consumers.

Native scalar Forms may specify octet-stream `length`, `signed` and `byteSeq`
parameters. The interpreter checks them against the raw type, quantity and
byte/word order and rejects conflicts, duplicates and unknown parameters.
Parameterized custom codecs, arrays and transformed values are not supported.
The ADAM examples in modsim use this shared representation; filenames mark
outputs as `*.generated.td.json` and only TMs are maintained by hand.

## Actual external Consumer

*Experimental: the `node-wot-0.9.2` export target.*

The `node-wot-0.9.2` export target is verified with pinned @node-wot/core and
@node-wot/binding-modbus 0.9.2. It emits standard TD Forms, removes acquisition
metadata and supplies octet-stream length/signed/byteSeq media parameters. The
external Consumer contains no project decoding or value conversion. Separate
operation Forms use FC16 for register writes, avoiding the client's FC6 byte
swapping. Word order has no effect on a single register.

Supported targets include 16/32-bit integers, 32/64-bit floats and scalar booleans.
Four read byte/word orders are verified. Multiword mixed-order writes are rejected
because this client cannot encode them correctly. Strings, arrays, 64-bit integers,
custom codecs, bit extraction, multipliers and value offsets fail by property name rather than
being stripped or misrepresented. Project TD output retains those semantics.
No HTTP/cache endpoint is declared without an actual service.

CI in this repository tests the source on the supported Python range, builds
the wheel and sdist, checks the installed wheel from outside the source tree,
and runs the Modpoll and Modsim test suites against the built wheel. The
node-wot interoperability gate remains in Modpoll and runs against its pinned
release.

## Reference fixture

The canonical tests/fixtures/modsim.tm.json is the four-block/37-property source; generated TDs are
artifacts. Tests cover
value/request equivalence, mixed orders, aliases, holes, UTF-8 byte capacities,
physical bit offsets, parameters and external read/write round trips.

### Point tables

*Experimental.*

`project_point_table(tm_bytes)` produces rows in acquisition member order.
Addresses are zero-based and quantities count the registers or bits read by
the individual Form. Read function codes are null for write-only points.
A writable flag records access without inferring a write function code.
Multipliers and value offsets are decimal strings when present; an offset of zero is null. Each readable row carries its
point fingerprint; write-only rows carry null.

## Point and model fingerprints

A point fingerprint identifies how one readable property is acquired and
decoded, independently of the file that contains it. A model fingerprint
identifies the set of readable point mappings of a whole model. Verification
statistics are keyed by the model fingerprint: titles, descriptions, units,
property names and member order do not change it, so a custom TM whose read
mappings are unchanged shares the fingerprint and statistics of its upstream
TM, while any change to a read mapping, or adding or
removing a readable point, starts a new one.

`point_fingerprints(model)` accepts a TM or TD, as a parsed document or exact
bytes, and returns `{property: fingerprint}` for every readable property.
`model_fingerprint(model)` returns the model fingerprint.
`modpoll-wot fingerprint FILE` prints both as JSON
(`{"model": ..., "points": {...}}`). The model is
instantiated without instance arguments, then each property's read Form is
reduced to this canonical object:

| Key | Value |
| --- | --- |
| `type` | Property DataSchema type |
| `modv:entity`, `modv:address`, `modv:quantity`, `modv:type` | From the Form; quantity is filled with its default |
| `modv:mostSignificantByte`, `modv:mostSignificantWord` | From the Form, defaulting to true |
| `modpoll:codec`, `modpoll:bit`, `modpoll:bitPacking` | Only when present |
| `modpoll:multiplier` | Only when present, as a plain decimal string (`0.1`, `-2.5`, `100`, `0`): no exponent, plus sign or superfluous zeros, one digit before a decimal point, and no sign for zero |
| `modpoll:valueOffset` | Only when present and not zero, as a plain decimal string like the multiplier |
| `modpoll:byteLength` | Always for `xsd:string`, filled with the full span capacity by default; never otherwise |

The fingerprint is `pf1:` followed by the lowercase SHA-256 hex digest of the
object serialized as UTF-8 JSON with sorted keys, no whitespace and non-ASCII
characters unescaped. Property names, titles, descriptions, units, ranges,
write Forms, endpoints and Unit IDs do not contribute. Flags that a type cannot
use, such as word order for a single register, are kept as written: equivalent
spellings may split statistics but never merge different mappings.
The model fingerprint is `mf1:` followed by the SHA-256 hex digest of the
sorted, deduplicated point fingerprints serialized as a JSON array without
whitespace. Aliases with identical mappings count once; write-only properties
do not contribute.
[tests/fixtures/modsim.fingerprints.json](https://github.com/top-maker/modpoll/blob/v2/packages/modpoll-wot/tests/fixtures/modsim.fingerprints.json)
pins the canonical strings, point fingerprints and model fingerprint of the
37-property fixture for other implementations. Changing either canonical form
requires a new prefix.
[tests/fixtures/conformance.fingerprints.json](https://github.com/top-maker/modpoll/blob/v2/packages/modpoll-wot/tests/fixtures/conformance.fingerprints.json) does the same for
`conformance.tm.json`, which covers every byte and word order and each Form extension; with
`conformance.data.json` it is also what the workspace integration tests serve with modsim and read with modpoll.
[tests/fixtures/edge-cases.fingerprints.json](https://github.com/top-maker/modpoll/blob/v2/packages/modpoll-wot/tests/fixtures/edge-cases.fingerprints.json) does it
for `edge-cases.tm.json`: scalar booleans in a bit table and in a register, content-type parameters, and multipliers
at every limit. In this file a write-only property has `null`, because it has no fingerprint. Read the numbers of
this model from its text: a tool that writes the file again may change them.
`tests/js-checker` computes them and checks all other shared vectors in JavaScript, without this package.

### Reserved keys

Two Form fields are reserved for later versions of the format, and every document that uses one is refused today.
Their place in the canonical object is already fixed, so that they cannot change an existing fingerprint:

| Form field | Later meaning | Value in the canonical object |
| --- | --- | --- |
| `modpoll:multiplierRegister` | Register, or some of its bits, that decides the factor: it holds the factor, its power of ten, or a code for which a table in the field gives the factor | An object with the register's own canonical mapping and how it is used, including such a table; never a property name, because names do not contribute |
| `modpoll:invalidValues` | Raw values that mean "no value" | The register bytes as received, in lower-case hexadecimal, as a sorted list without duplicates |

With `modpoll:multiplierRegister` the value is always in the fixed unit that the property declares, such as kWh or
seconds: a code decides only the factor, never the unit. A code that is not in the table gives no value. How the
table is written is not decided yet.

Each example is the canonical object of a signed 16-bit register, shown with line breaks.

With a power of ten in register 11. The names `mapping` and `use` inside the object are only an illustration; the
version that adds the field defines them:

```json
{
  "modpoll:multiplierRegister": {
    "mapping": {
      "modv:address": 11,
      "modv:entity": "HoldingRegister",
      "modv:mostSignificantByte": true,
      "modv:mostSignificantWord": true,
      "modv:quantity": 1,
      "modv:type": "xsd:short",
      "type": "integer"
    },
    "use": "power-of-ten"
  },
  "modv:address": 10,
  "modv:entity": "HoldingRegister",
  "modv:mostSignificantByte": true,
  "modv:mostSignificantWord": true,
  "modv:quantity": 1,
  "modv:type": "xsd:short",
  "type": "number"
}
```

With two raw values that mean "no value":

```json
{
  "modpoll:invalidValues": ["7fff", "8000"],
  "modv:address": 10,
  "modv:entity": "HoldingRegister",
  "modv:mostSignificantByte": true,
  "modv:mostSignificantWord": true,
  "modv:quantity": 1,
  "modv:type": "xsd:short",
  "type": "integer"
}
```

A key is added only when its field is present, so the canonical text of every point without these fields stays the
same byte for byte. A point with one of them has a key that no older text contains, so it never shares a fingerprint
with a point that is read differently.

### Rejection vectors

An implementation that accepts or stores Thing Models without this package, such as a web service, must refuse what
this loader refuses. `tests/fixtures/conformance.rejections.json`, next to the fingerprint vectors,
lists documents that must be refused: each vector is a JSON Patch (RFC 6902, `add`, `replace` and `remove` only)
applied to `conformance.tm.json`, with the name of the rule that refuses the result. The unchanged model must be
accepted. The rule names group the vectors for readers and are not an error code contract; `schema` marks a vector
that one of the bundled JSON Schemas already refuses. When a vector has `field`, the message must name that field
and its place; the value is its JSON Pointer (RFC 6901). Two differences cannot be expressed as vectors, because they
disappear when most parsers read the JSON: duplicate object keys, and an integer written as a float such as `1.0`.
Both are refused.

| Rule | Refused |
| --- | --- |
| `old-version`, `old-namespace` | The version 0.2, or the address of the `modpoll` prefix of profile 0.2 |
| `profile-version`, `vocabulary-alias` | Another version than 1.0, or an alias bound otherwise or not at all |
| `placeholder-unbound`, `placeholder-malformed` | A placeholder without a value, or a broken one |
| `reserved-field`, `unknown-field` | A [reserved](#reserved-keys) field on a Form, or any other [unknown field](#unknown-fields) |
| `import`, `root-feature` | An [unsupported feature](#unsupported-features) |
| `security-scheme`, `security-undefined` | A scheme other than `nosec`, or an unknown name in `security` |
| `title-blank` | No title or a blank one |
| `info-object`, `info-size` | [`modpoll:info`](#remarks) that is no object, or too large |
| `tag-form`, `tag-channel`, `tag-second`, `tag-repeated`, `tag-place` | A [reading tag](#reading-tags) with a wrong name or channel number, two on a property, one reading twice, or elsewhere |
| `document-kind` | A TD Form without `href` |
| `schema` | What only a JSON Schema refuses, such as a missing member, a wrong JSON type or a value outside its list |
| `removed-codec` | The codec `bool`, `bool8` or `bool16` |
| `codec`, `raw-type-missing` | A codec on another raw type, or `xsd:hexBinary` without codec |
| `span`, `group-span` | A span or integer of a Form or block that is not allowed |
| `group-member`, `group-member-span`, `property-ungrouped` | A member that is unknown or listed twice, outside its group, or a property in no group |
| `href-invalid`, `href-disagrees`, `unit-id-inconsistent` | See `href` above |
| `operation`, `forms-cover-access`, `read-only-table` | A second or not allowed operation, a missing one, or a writable property in a read-only table |
| `forms-disagree`, `offset-forms` | Read and write Form that differ, or differ in the offset; `field` is the offset of the write Form |
| `boolean-property`, `boolean-scalar-quantity` | `xsd:boolean` and the property type do not fit, or a scalar boolean of more than one |
| `bit-raw-type` | `modpoll:bit` outside a register `xsd:unsignedShort` |
| `property-type` | Another property type than the table allows, or a fractional multiplier on an `integer` |
| `boolean-multiplier`, `multiplier` | A multiplier on an `xsd:boolean` point, or on a string or `modpoll:bit` point |
| `multiplier-digits`, `multiplier-range`, `multiplier-number`, `multiplier-text` | Too many digits, outside the range, a JSON number that must be a string, or a decimal with space or a line break around it |
| `offset-not-numeric`, `offset-integer`, `offset-digits`, `offset-range`, `offset-number`, `offset-text` | The same for the offset, which only a numeric point of a fitting type may have |
| `byte-length-not-string`, `quantity-width` | `modpoll:byteLength` on another type, or a quantity or byte length that does not fit |
| `bit-packing-missing`, `bit-packing-misplaced` | See `modpoll:bitPacking` above |
| `media-type` | A `contentType` parameter that is not allowed |

When a document breaks several rules, the name is that of the first in this order: version and aliases,
placeholders, unknown fields, `document-kind`, `info-object`, `removed-codec` and the `-text` rules, the schemas,
then the others.

### Acceptance vectors

`tests/fixtures/conformance.acceptances.json` lists documents that must be accepted, as patches of the same kind
applied to the same model; `case` only names the vector. Each patched document keeps the model fingerprint and
every point fingerprint in the file named by `fingerprints`, except where an optional field says otherwise:

- `points`: the fingerprints of the properties that the patch adds or changes, or null for a write-only property.
- `fingerprint`: the model fingerprint, when the patch changes it.
- `readings`: the reading tags of all readable points, each with `reading`, `group` and `channel`. Without this
  field no readable point has a tag.

An implementation that exports documents must also copy `modpoll:info` unchanged in these vectors.

### Raw values and results

`tests/fixtures/value-offset.values.json` lists raw values with their results. Each vector has the raw type as `type`,
the `multiplier` and the `offset` as written in the Form, or null for an absent field, and `values`: pairs of a raw value
and its result. All numbers are strings, so that no JSON parser rounds them. The result for an integer raw type is the
exact decimal, before its conversion to a double. The result for `xsd:float` and `xsd:double` is the shortest decimal of
the double.

## Verification reports

*Experimental: this section with its subsections, the report schema and the functions named in it.*

A verification report records one reading of a Thing Model on a physical device. Its schema is
[schemas/verification-report-6.json](https://github.com/top-maker/modpoll/blob/v2/packages/modpoll-wot/modpoll_wot/schemas/verification-report-6.json)
(JSON Schema 2020-12). It is the only report version accepted: for a report of an older version, read the device
again. Verification reports are experimental and may change in a minor version. A report carries:

- Optional `product`: the catalog product ID `<manufacturer>/<model-number>`. The receiving
  service resolves the product from the model fingerprint, so tools do not need to know it;
  older reports may still carry it. A fingerprint that matches no known product is rejected.
- `model`: the SHA-256 of the exact TM bytes, its model fingerprint and its
  source. Catalog models add the 40-character catalog commit as `ref`; the
  product ID and commit identify the package's `model.tm.json`. Custom TMs add
  an opaque version reference. Local models add no `ref`.
- `tool`: the reporting tool's name and version, and the modpoll-wot version.
- `transport` (`tcp` or `rtu`) and the reading `date`.
- Optional `environment`: chassis product ID, firmware and a short
  configuration note, such as an input range code.
- `points`: 1 to 32 entries, which need not cover the model. Each has the
  property name, its fingerprint, the read result (`ok`, `exception` with its
  exception code, `no-response` or `not-tested`) and `expected`, the user's
  judgment of the value: `confirmed`, `rejected` or `unchecked`. Only a
  successful read can be judged.
- `identity` and `const` on an identity point that was read: `match` or
  `mismatch`, and the constant it was compared with, see below.

A report describes two levels, and neither verifies a whole Thing Model:

- *Communication verified:* every point in the report has the result `ok`, and
  every identity point has `match`. The addresses answer and can be decoded; the
  values may still be wrong.
- *Value confirmed:* the user compared this named point with the device's
  display, a meter or a known signal, and it agreed. It holds for that point only.

A report says nothing about points it does not list, including the second and
later channels of a group of numbered readings. A wrong address that answers
also passes unless someone compares the value, and a report cannot prove that a
device was read.

### Identity points in a report

[Identity points](#identity-points) are part of the format; how a report uses them is described here.
`identity_constants(model)` lists them. A tool compares the value it reads
with the constant on the local computer and reports only the result, so the
value read never leaves the computer. `identity_result(const, value)`
applies JSON Schema `const` equality: numbers compare by value (`137` equals
`137.0`), booleans never equal numbers, and strings compare exactly, so a value
with a multiplier, a decimal offset or a float raw type should not be an identity point.
Every successfully read identity point carries `identity` and `const`, the
constant of the Thing Model (never the value read), and no other point does; a
failed read carries neither. A report with a `mismatch` was read on different
hardware, so receiving services do not count it.

The schema rejects every other field. Endpoints, Unit IDs, serial numbers and
read values therefore cannot be sent. Configuration notes are free text, so
the reporting tool shows the report for review before upload. Review
markers and account data belong to the receiving service, not the report.

`validate_report(report, model=tm_bytes)` and
`modpoll-wot validate-report REPORT [--model TM]` check the schema and unique
properties. With the model, they also check its hash and model fingerprint, that
every point names a readable property with a matching fingerprint, that
`identity` and `const` appear exactly on the successfully read identity points,
and that `const` is the constant of the model.

### Checking a report

A receiver of reports compares a report with the Thing Models that it holds for one product.
`check_report(report, models)` is the reference for this. `models` holds the exact bytes of each Thing
Model of the product, the default one first:

```python
import json
from pathlib import Path
from modpoll_wot import ReportError, check_report

report = json.loads(Path("report.json").read_text(encoding="utf-8"))
models = [Path(name).read_bytes() for name in ("default.tm.json", "extended.tm.json")]
try:
    result = check_report(report, models)
except ReportError as refusal:
    print(refusal)
else:
    print(f"{result.verified} of {result.readings} common readings verified, "
          f"{result.points} points in the Thing Model")
```

A report that is not valid is refused. A Thing Model then fits the report when:

1. it has a readable point for every fingerprint in the report, and
2. every identity point of it is in the report, with `match` and the same `const`, compared as above. Two
   products can have the same mapping and differ only in this constant.

If several Thing Models fit, the one with the SHA-256 in the report is returned, or else the first. If none
fits, `ReportError` gives the reason for each. A report is never checked against two Thing Models together.
A Thing Model that is not valid for this version does not fit, and its problem is its reason.
Nothing else is checked: the product named in the report, its source and its model fingerprint do not decide.
Choosing the product when the report names none stays with the caller.

The result has the fitting `model` as given and, from that Thing Model and not from the report:

- `readings`: the number of [common readings](#reading-tags) tagged in it. A group of numbered readings
  counts once.
- `verified`: how many of them are verified. A reading is verified when the report has its point with the
  result `ok` and the value was not `rejected`. A group is verified when at least one of its points was read
  and none was rejected.
- `points`: the number of its readable points.
- `rejected`: the names of its points whose value the user rejected.

Points are matched by fingerprint, so the names in a report may differ from those of the receiver. An entry
of the report belongs to the point of its name when the fingerprint agrees, and otherwise to every point
with that fingerprint.

The result does not prove that the Thing Model is verified. It says nothing about points that the report does
not list, including the other channels of a group. A wrong address that answers passes unless someone
compared the value, and nothing proves that a device was read at all. Say so wherever the numbers are shown.
A receiver may set its own minimum.

## Tool sessions and Workspace references

*Experimental.*

A tool such as modpoll or modsim signs in to ModioHub with the browser authorization flow
(OAuth 2.0 device authorization grant) and receives a tool session token that lives 7 days.
This package only defines where the token is kept and how a Workspace Thing Model is named, so
that a login made by any tool works for every tool on the same computer. It makes no request.

- **Token**: `MODIOHUB_TOKEN` in the environment wins; otherwise the credentials file. `MODIOHUB_URL` names
  another server (an origin, https unless local; default `https://modiohub.com`).
- **File**: `MODIOHUB_CREDENTIALS`, else `modiohub/credentials.json` under `$XDG_CONFIG_HOME` (default
  `~/.config`) or `%APPDATA%`. Mode `0600` in a `0700` directory; a file other users can read is refused.
  Content: `{"version": 1, "servers": {"<origin>": {"token", "expiresAt", "githubUser"}}}`. Each server
  keeps its own login; an expired token is ignored.
- **Reference**: `modiohub:<id>@<version>` names a version of a custom Thing Model. The id is the 16
  characters of the custom Thing Model, the version a number or `latest` (the default). Shared versions
  can be read without a login.

`load_session`, `save_session`, `forget_session`, `server_url` and `parse_reference` implement this.

## Simulation data

*Experimental.*

Simulation data describes the values a simulator serves for one device of a
Thing Model. Its schema is
[schemas/simulation-data-1.json](https://github.com/top-maker/modpoll/blob/v2/packages/modpoll-wot/modpoll_wot/schemas/simulation-data-1.json)
(JSON Schema 2020-12), and Modsim loads it with `--data`.

| Field | Meaning |
| --- | --- |
| `version` | `"1"`, required |
| `initial` | Property name to static value; the default way to give a value |
| `generators` | Property name to a changing value: `constant` (`value`), `sine` (`center`, `amplitude`, positive `period`), `ramp` (`start`, `rate`, `minimum`, `maximum`) or `noise` (`minimum`, `maximum`) |
| `bindings` | Target property name to the source property it follows |
| `tick` | Update interval in seconds, at least 0.001, default 1 |
| `seed` | Random seed, default 0 |
| `writePolicy` | `hold` (default) or `overwrite`: whether a generator overwrites client writes |

Values are engineering values as Modpoll reads them. Every other field is
rejected, so simulation data never carries executable code; simulator
behavior scripts are configured in the simulator itself. Simulation data is
not a Modbus data table (`modv:entity`).

A Modpoll `--export` snapshot is accepted as simulation data. A document
without `version` is a snapshot, mapping device titles to point values; the
`version` key alone decides the shape. `load_simulation_data(document,
title=..., properties=...)` takes the device entry whose title matches, or the
only entry, and returns its values as `initial`. Points Modpoll could not read
(`null`) are left out and listed in `unread`. A `timestamp` entry is a point
only when the model has a property of that name. With `properties`, every
referenced name must be a property of the model. Snapshots are instance data:
they stay on the user's computer and are never part of a catalog, Thing Model
or verification report.

`exact_value(raw, multiplier, offset)` returns raw × multiplier + offset: the exact `Decimal` for an integer, and a
float in double precision for a float. `scaled_value` takes the same arguments and returns the number that Modpoll shows
for a point with an offset. `exact_raw(value, multiplier, offset)` is the opposite direction, as an exact `Fraction`.

`scaled_raw(value, multiplier, offset)` returns the raw integer behind a scaled value; the offset is optional.
It accepts the raw integer times the multiplier as an exact decimal (`230.1`
with `0.1`) or exactly the float Modpoll computes, `float(raw) *
float(multiplier)` (`230.10000000000002` with `0.1`), and rejects everything
else without a tolerance threshold, so any value Modpoll exports can be served
again unchanged. With an offset, the float it accepts is the double nearest to the exact value.

`modpoll-wot validate DATA --kind data` checks a data document or snapshot.

