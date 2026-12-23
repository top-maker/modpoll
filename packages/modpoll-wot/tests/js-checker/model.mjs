// The format rules of profile 1.0 and the fingerprints pf1 and mf1, written from CONTRACT.md and
// profile.md. check() returns the model, or throws a Refusal with the name of the rule.
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { isIntegral, scale } from "./decimal.mjs";
import { writtenAsFloat } from "./json.mjs";

export class Refusal extends Error {
  constructor(rule, place, reason) {
    super(`${rule}: ${place}: ${reason}`);
    this.rule = rule;
    this.place = place;
  }
}
const refuse = (rule, place, reason) => {
  throw new Refusal(rule, place, reason);
};

const VERSION = "1.0";
// The vocabulary addresses are those of the table in profile.md, "Source and instances".
const profile = readFileSync(new URL("../../profile.md", import.meta.url), "utf8");
export const ALIASES = Object.fromEntries(
  ["modpoll", "modv", "xsd"].map((prefix) => [
    prefix,
    new RegExp(`^\\| \`${prefix}\` \\| \`([^\`]+)\` \\|$`, "m").exec(profile)[1],
  ]),
);
const OLD_NAMESPACE = "https://top-maker.github.io/modpoll/vocab/wot-modbus#";

const ENTITIES = { Coil: 2000, DiscreteInput: 2000, InputRegister: 125, HoldingRegister: 125 };
const BIT_TABLES = ["Coil", "DiscreteInput"];
const READ_ONLY_TABLES = ["DiscreteInput", "InputRegister"];
const INTEGERS = { "xsd:unsignedShort": 1, "xsd:short": 1, "xsd:unsignedInt": 2, "xsd:int": 2, "xsd:unsignedLong": 4, "xsd:long": 4 };
const WIDTHS = { ...INTEGERS, "xsd:float": 2, "xsd:double": 4 };
const RAW_TYPES = [...Object.keys(WIDTHS), "xsd:boolean", "xsd:string", "xsd:hexBinary"];
const FORM_FIELDS = new Set([
  "href", "op", "contentType",
  "modv:entity", "modv:address", "modv:quantity", "modv:type", "modv:mostSignificantByte", "modv:mostSignificantWord", "modv:unitID",
  "modpoll:multiplier", "modpoll:valueOffset", "modpoll:bit", "modpoll:codec", "modpoll:byteLength", "modpoll:bitPacking",
]);
const BLOCK_FIELDS = new Set(["modv:entity", "modv:address", "modv:quantity", "modpoll:members"]);
const RESERVED = new Set(["modpoll:multiplierRegister", "modpoll:invalidValues"]);
const ROOT_FEATURES = ["actions", "events", "links", "forms", "uriVariables", "base", "tm:optional", "tm:extends"];
const ROOT_EXTENSIONS = new Set(["modpoll:version", "modpoll:acquisition", "modpoll:info"]);
const NAME_MAPS = new Set(["properties", "securityDefinitions", "schemaDefinitions", "uriVariables"]);
const OPERATIONS = ["readproperty", "writeproperty"];
const TAG = "modpoll:reading/";

const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
const list = (value) => (value === undefined ? [] : Array.isArray(value) ? value : [value]);
const pointer = (place, key) => `${place}/${String(key).replaceAll("~", "~0").replaceAll("/", "~1")}`;
const empty = (value) => (isObject(value) || Array.isArray(value) || typeof value === "string" ? Object.keys(value).length === 0 : value === undefined);

/** Every value of the document outside modpoll:info, with its place. */
function* walk(value, path = []) {
  yield [value, path];
  if (value === null || typeof value !== "object") return;
  for (const [key, child] of Object.entries(value)) {
    if (!path.length && key === "modpoll:info") continue;
    yield* walk(child, [...path, key]);
  }
}
const placeOf = (path) => path.reduce(pointer, "");

function checkVersion(document) {
  const version = document["modpoll:version"];
  if (version === "0.2") refuse("old-version", "/modpoll:version", "identifier of profile 0.2");
  const context = list(document["@context"]);
  const maps = context.filter(isObject);
  if (maps.some((map) => map.modpoll === OLD_NAMESPACE)) refuse("old-namespace", "/@context", "identifier of profile 0.2");
  if (version !== VERSION) refuse("profile-version", "/modpoll:version", "unsupported executable profile");
  for (const [prefix, address] of Object.entries(ALIASES)) {
    const bound = maps.filter((map) => prefix in map).map((map) => map[prefix]);
    if (!bound.length || bound.some((value) => value !== address)) refuse("vocabulary-alias", "/@context", `${prefix} must be ${address}`);
  }
}

function checkPlaceholders(document) {
  for (const [value, path] of walk(document)) {
    const texts = [path.at(-1) ?? "", typeof value === "string" ? value : ""];
    for (const text of texts) {
      const rest = text.replace(/\{\{[^{}]*\}\}/g, "");
      if (rest.includes("{{") || rest.includes("}}")) refuse("placeholder-malformed", placeOf(path), "malformed TM placeholder");
      if (rest !== text) refuse("placeholder-unbound", placeOf(path), "unbound TM placeholder");
    }
  }
}

/** Imports, unsupported root features and unknown fields. */
function checkFields(document) {
  for (const [value, path] of walk(document)) {
    if (isObject(value) && "tm:ref" in value) refuse("import", pointer(placeOf(path), "tm:ref"), "imports are not supported");
  }
  for (const key of ROOT_FEATURES) {
    if (!empty(document[key])) refuse("root-feature", pointer("", key), "unsupported executable profile feature");
  }
  for (const [value, path] of walk(document)) {
    if (!isObject(value) || path[0] === "@context") continue; // @context maps prefixes to addresses
    if (isNameMap(path)) continue;
    const inForm = path.length === 4 && path[0] === "properties" && path[2] === "forms";
    const inBlock = path.length === 2 && path[0] === "modpoll:acquisition";
    for (const key of Object.keys(value)) {
      const field = pointer(placeOf(path), key);
      let allowed;
      if (inForm || inBlock) {
        if (inForm && RESERVED.has(key)) refuse("reserved-field", field, "reserved for a later version");
        allowed = (inForm ? FORM_FIELDS : BLOCK_FIELDS).has(key);
      } else {
        const prefixed = key.startsWith("modpoll:") || key.startsWith("modv:");
        allowed = !prefixed || (!path.length && ROOT_EXTENSIONS.has(key));
      }
      if (!allowed) refuse("unknown-field", field, "unsupported field");
    }
  }
}

/** Whether the keys of the object at this place are names, not fields. */
const isNameMap = (path) => NAME_MAPS.has(path.at(-1)) && !(path.length > 1 && isNameMap(path.slice(0, -1)));

function checkDocument(document) {
  if (document.title === undefined || (typeof document.title === "string" && !document.title.trim())) {
    refuse("title-blank", "/title", "title cannot be empty");
  }
  const definitions = document.securityDefinitions ?? {};
  for (const [name, definition] of Object.entries(definitions)) {
    if (definition?.scheme !== "nosec") refuse("security-scheme", pointer(pointer("/securityDefinitions", name), "scheme"), "supports only nosec");
  }
  for (const name of list(document.security)) {
    if (!Object.hasOwn(definitions, name)) refuse("security-undefined", "/security", `${name} is not in securityDefinitions`);
  }
  const info = document["modpoll:info"];
  if (info !== undefined) {
    if (Buffer.byteLength(JSON.stringify(info)) > 16384) refuse("info-size", "/modpoll:info", "larger than 16384 bytes");
  }
}

function readingTags(document) {
  const tags = {};
  const used = new Map();
  for (const [value, path] of walk(document)) {
    if (path.at(-1) !== "@type" && path.at(-2) !== "@type") continue;
    if (typeof value !== "string" || !value.startsWith("modpoll:") || path[0] === "@context") continue;
    const place = placeOf(path);
    if (path[0] !== "properties" || path[2] !== "@type") refuse("tag-place", place, "only a property may have a modpoll: tag");
    const name = value.slice(TAG.length);
    const parts = name.split("/");
    const part = /^[a-z0-9]+(-[a-z0-9]+)*$/;
    if (!value.startsWith(TAG) || name.length > 128 || parts.length > 8 || !parts.every((text) => part.test(text))) {
      refuse("tag-form", place, `${value} is not a reading tag`);
    }
    const numbered = /^(.*)-([0-9]+)$/.exec(name);
    if (numbered && !/^(0|[1-9][0-9]{0,5})$/.test(numbered[2])) refuse("tag-channel", place, "invalid channel number");
    const property = path[1];
    if (Object.hasOwn(tags, property)) refuse("tag-second", place, "more than one reading tag");
    if (used.has(name)) refuse("tag-repeated", place, `already tagged on property ${used.get(name)}`);
    used.set(name, property);
    tags[property] = { reading: name, group: numbered ? numbered[1] : null, channel: numbered ? Number(numbered[2]) : null };
  }
  return tags;
}

function integerField(form, key, place, rule, minimum, maximum, fallback) {
  if (!(key in form)) return fallback;
  const value = form[key];
  if (!Number.isInteger(value) || writtenAsFloat(form, key) || value < minimum || value > maximum) {
    refuse(rule, pointer(place, key), `expected an integer from ${minimum} to ${maximum}`);
  }
  return value;
}

function scaleField(form, key, place, kind) {
  if (!(key in form)) return null;
  const { text, refusal } = scale(form[key]);
  const reasons = {
    number: "write it as a decimal string",
    text: "expected a decimal number",
    digits: "more than 15 significant digits",
    range: "zero or a magnitude from 1e-30 to 1e30",
  };
  if (refusal) refuse(`${kind}-${refusal}`, pointer(place, key), reasons[refusal]);
  return text;
}

/** The mapping that one Form describes, checked against its property. */
function mapping(form, property, place) {
  const entity = form["modv:entity"];
  const raw = form["modv:type"];
  if (!(entity in ENTITIES)) refuse("schema", pointer(place, "modv:entity"), "unknown entity");
  if (!RAW_TYPES.includes(raw)) refuse("raw-type-missing", pointer(place, "modv:type"), "unsupported or missing raw type");
  const address = integerField(form, "modv:address", place, "span", 0, 65535);
  const quantity = integerField(form, "modv:quantity", place, "span", 1, ENTITIES[entity], 1);
  if (address === undefined || address + quantity > 65536) refuse("span", place, "invalid Modbus span");
  const type = property.type;
  const bits = BIT_TABLES.includes(entity);
  const codec = form["modpoll:codec"];
  const bit = "modpoll:bit" in form ? integerField(form, "modpoll:bit", place, "bit-raw-type", 0, 15) : undefined;
  const packing = form["modpoll:bitPacking"];
  if (codec !== undefined && (codec !== "float16" || raw !== "xsd:hexBinary")) refuse("codec", place, "unsupported or redundant codec");
  if (raw === "xsd:hexBinary" && codec === undefined) refuse("raw-type-missing", place, "xsd:hexBinary needs modpoll:codec");
  const booleanArray = type === "array" && property.items?.type === "boolean";
  if (bit !== undefined) {
    if (bits || raw !== "xsd:unsignedShort") refuse("bit-raw-type", place, "bit extraction requires a register unsignedShort");
    if (type !== "boolean") refuse("property-type", place, "a bit is a boolean property");
  } else if (type === "boolean" || booleanArray || raw === "xsd:boolean") {
    if (raw !== "xsd:boolean" || !(type === "boolean" || (booleanArray && bits))) refuse("boolean-property", place, "invalid boolean property");
    if (type === "boolean" && quantity !== 1) refuse("boolean-scalar-quantity", place, "scalar boolean requires quantity 1");
    if (booleanArray && ((property.minItems ?? quantity) !== quantity || (property.maxItems ?? quantity) !== quantity)) {
      refuse("boolean-property", place, "invalid boolean property");
    }
  }
  const boolean = type === "boolean" || booleanArray;
  if ("modpoll:multiplier" in form && (boolean || raw === "xsd:string")) {
    const rule = raw === "xsd:boolean" ? "boolean-multiplier" : "multiplier";
    refuse(rule, pointer(place, "modpoll:multiplier"), "only a numeric point may have a multiplier");
  }
  const numeric = !boolean && raw !== "xsd:string";
  if ("modpoll:valueOffset" in form && !numeric) {
    refuse("offset-not-numeric", pointer(place, "modpoll:valueOffset"), "only a numeric point may have an offset");
  }
  const multiplier = scaleField(form, "modpoll:multiplier", place, "multiplier");
  const offset = scaleField(form, "modpoll:valueOffset", place, "offset");
  if (!boolean) {
    const expected = raw === "xsd:string" ? ["string"] : raw in INTEGERS ? ["integer", "number"] : ["number"];
    if (!expected.includes(type)) refuse("property-type", place, "property type disagrees with the raw type");
  }
  if (type === "integer") {
    if (offset !== null && !isIntegral(offset)) refuse("offset-integer", pointer(place, "modpoll:valueOffset"), "a property of type integer needs an integral offset");
    if (multiplier !== null && !isIntegral(multiplier)) refuse("property-type", place, "property type disagrees with the multiplier");
  }
  if ("modpoll:byteLength" in form && raw !== "xsd:string") refuse("byte-length-not-string", pointer(place, "modpoll:byteLength"), "byteLength only applies to strings");
  const packed = bits && !boolean;
  if (packed && packing !== "legacy-msb") refuse("bit-packing-missing", place, "requires explicit legacy-msb packing");
  if (!packed && packing !== undefined) refuse("bit-packing-misplaced", pointer(place, "modpoll:bitPacking"), "bitPacking is only for numbers and strings in bit tables");
  // The number of bytes that the Form spans.
  const span = bits ? quantity / 8 : quantity * 2;
  const width = raw === "xsd:hexBinary" ? 1 : WIDTHS[raw];
  if (bit !== undefined && quantity !== 1) refuse("quantity-width", place, "a bit is in one register");
  if (!boolean && bit === undefined && width !== undefined && span !== width * 2) refuse("quantity-width", place, "quantity disagrees with raw codec width");
  if (packed && !Number.isInteger(span / 2)) refuse("quantity-width", place, "quantity disagrees with raw codec width");
  const byteLength = raw === "xsd:string" ? integerField(form, "modpoll:byteLength", place, "quantity-width", Math.max(1, span - 1), span, span) : undefined;
  if (form.contentType !== undefined) checkContentType(form, type, raw, span, place);

  return {
    type,
    "modv:entity": entity,
    "modv:address": address,
    "modv:quantity": quantity,
    "modv:type": raw,
    "modv:mostSignificantByte": form["modv:mostSignificantByte"] ?? true,
    "modv:mostSignificantWord": form["modv:mostSignificantWord"] ?? true,
    ...(codec !== undefined && { "modpoll:codec": codec }),
    ...(bit !== undefined && { "modpoll:bit": bit }),
    ...(packing !== undefined && { "modpoll:bitPacking": packing }),
    ...(multiplier !== null && { "modpoll:multiplier": multiplier }),
    ...(offset !== null && offset !== "0" && { "modpoll:valueOffset": offset }),
    ...(byteLength !== undefined && { "modpoll:byteLength": byteLength }),
  };
}

function checkContentType(form, type, raw, length, place) {
  const field = pointer(place, "contentType");
  const [media, ...parameters] = form.contentType.split(";");
  if (media !== "application/octet-stream") refuse("media-type", field, "unsupported binary media parameter");
  const byte = form["modv:mostSignificantByte"] ?? true;
  const word = form["modv:mostSignificantWord"] ?? true;
  const order = `${byte === word ? (byte ? "BIG" : "LITTLE") : byte ? "LITTLE" : "BIG"}_ENDIAN${byte === word ? "" : "_BYTE_SWAP"}`;
  const expected = { length: String(length), signed: String(!raw.startsWith("xsd:unsigned")), byteSeq: order };
  const native = raw in WIDTHS && ["integer", "number"].includes(type) && !["modpoll:multiplier", "modpoll:valueOffset", "modpoll:codec", "modpoll:bit", "modpoll:bitPacking"].some((key) => key in form);
  if (parameters.length && !native) refuse("media-type", field, "binary media parameters need a native scalar value");
  const seen = new Set();
  for (const parameter of parameters) {
    const [name, value] = parameter.split("=").map((text) => text.trim());
    if (seen.has(name) || expected[name] !== value) refuse("media-type", field, "invalid binary media parameter");
    seen.add(name);
  }
}

function checkHref(form, at, place, units) {
  if (form["modv:unitID"] !== undefined) units.add(integerField(form, "modv:unitID", place, "unit-id-inconsistent", 1, 254));
  if (form.href === undefined) return;
  const match = /^modbus\+tcp:\/\/(?:\[[0-9a-fA-F:.]+\]|[^/?#@:[\]\s]+)(?::([0-9]+))?\/([0-9]+)\/([0-9]+)(?:\?quantity=([0-9]+))?$/.exec(form.href);
  const field = pointer(place, "href");
  if (!match || Number(match[1] ?? 502) < 1 || Number(match[1] ?? 502) > 65535 || Number(match[2]) < 1 || Number(match[2]) > 254) {
    refuse("href-invalid", field, "invalid concrete Modbus TCP href");
  }
  if (Number(match[3]) !== at["modv:address"] || Number(match[4] ?? 1) !== at["modv:quantity"]) {
    refuse("href-disagrees", field, "href disagrees with the Form");
  }
  units.add(Number(match[2]));
}

/** The rules that say more than the schemas do about the same field, so they come first. */
function checkBeforeSchemas(document) {
  if ("modpoll:info" in document && !isObject(document["modpoll:info"])) refuse("info-object", "/modpoll:info", "expected an object");
  for (const [name, property] of Object.entries(document.properties ?? {})) {
    for (const [index, form] of list(property?.forms).entries()) {
      const place = `${pointer("/properties", name)}/forms/${index}`;
      if (["bool", "bool8", "bool16"].includes(form?.["modpoll:codec"])) {
        refuse("removed-codec", pointer(place, "modpoll:codec"), "use one modpoll:bit point for each bit");
      }
      for (const [field, kind] of [["modpoll:multiplier", "multiplier"], ["modpoll:valueOffset", "offset"]]) {
        const value = form?.[field];
        if (typeof value === "string" && value !== value.trim() && scale(value.trim()).refusal !== "text") {
          refuse(`${kind}-text`, pointer(place, field), "expected a decimal number");
        }
      }
    }
  }
}

/** A document that is not a Thing Model is a Thing Description: each Form needs an address. */
function checkHrefPresent(document) {
  for (const [name, property] of Object.entries(document.properties ?? {})) {
    for (const [index, form] of list(property?.forms).entries()) {
      if (form?.href === undefined) refuse("document-kind", `${pointer("/properties", name)}/forms/${index}`, "'href' is a required property");
    }
  }
}

/** The read mapping of each property, or null for a write-only property. */
function checkProperties(document) {
  const points = new Map();
  const units = new Set();
  for (const [name, property] of Object.entries(document.properties ?? {})) {
    const place = pointer("/properties", name);
    const access = { readproperty: property.writeOnly !== true, writeproperty: property.readOnly !== true };
    const byOperation = {};
    for (const [index, form] of (property.forms ?? []).entries()) {
      const at = `${place}/forms/${index}`;
      const operations = form.op === undefined ? OPERATIONS.filter((op) => access[op]) : list(form.op);
      const found = mapping(form, property, at);
      checkHref(form, found, at, units);
      for (const operation of operations) {
        if (!access[operation] || byOperation[operation]) refuse("operation", at, "ambiguous or invalid operation");
        byOperation[operation] = { ...found, place: at, written: form["modpoll:multiplier"] };
      }
    }
    const { readproperty: read, writeproperty: write } = byOperation;
    if (OPERATIONS.some((op) => access[op] !== Boolean(byOperation[op]))) refuse("forms-cover-access", place, "Forms must cover property access");
    for (const found of [read, write]) {
      if (found && READ_ONLY_TABLES.includes(found["modv:entity"]) && property.readOnly !== true) {
        refuse("read-only-table", place, "read-only table requires readOnly");
      }
    }
    if (read && write) {
      if ((read["modpoll:valueOffset"] ?? "0") !== (write["modpoll:valueOffset"] ?? "0")) {
        refuse("offset-forms", `${write.place}/modpoll:valueOffset`, "the read and the write Form need the same offset");
      }
      // The multiplier is compared as written; everything else as in the canonical object.
      const same = ({ place: _, written, ...found }) => JSON.stringify([written, canonical({ ...found, "modpoll:multiplier": null })]);
      if (same(read) !== same(write)) refuse("forms-disagree", place, "read/write Forms disagree");
    }
    const { place: _, written, ...point } = read ?? write ?? {};
    points.set(name, { mapping: point, readable: Boolean(read) });
  }
  if (units.size > 1) refuse("unit-id-inconsistent", "/properties", "inconsistent Unit IDs");
  return points;
}

function checkGroups(document, points) {
  const grouped = new Set();
  for (const [index, group] of list(document["modpoll:acquisition"]).entries()) {
    const place = `/modpoll:acquisition/${index}`;
    const entity = group["modv:entity"];
    const address = integerField(group, "modv:address", place, "group-span", 0, 65535);
    const quantity = integerField(group, "modv:quantity", place, "group-span", 1, ENTITIES[entity] ?? 0);
    if (address === undefined || quantity === undefined || address + quantity > 65536) refuse("group-span", place, "invalid group span");
    for (const name of list(group["modpoll:members"])) {
      const point = points.get(name)?.mapping;
      if (!point) refuse("group-member", place, `unknown or duplicate member ${name}`);
      if (grouped.has(name)) refuse("group-member", place, `unknown or duplicate member ${name}`);
      grouped.add(name);
      const start = point["modv:address"];
      if (point["modv:entity"] !== entity || start < address || start + point["modv:quantity"] > address + quantity) {
        refuse("group-member-span", place, `member outside group or wrong entity: ${name}`);
      }
    }
  }
  for (const name of points.keys()) {
    if (!grouped.has(name)) refuse("property-ungrouped", pointer("/properties", name), "a property belongs to exactly one acquisition group");
  }
}

/** UTF-8 JSON with sorted keys and no whitespace. */
const canonical = (object) => JSON.stringify(Object.fromEntries(Object.keys(object).sort().map((key) => [key, object[key]])));
const digest = (prefix, text) => `${prefix}:${createHash("sha256").update(text, "utf8").digest("hex")}`;

/** Checks a parsed TM or TD and returns its points, fingerprints and reading tags. */
export function check(document, { schema } = {}) {
  if (!isObject(document)) refuse("schema", "", "expected an object");
  checkVersion(document);
  checkPlaceholders(document);
  checkFields(document);
  const isThingModel = list(document["@type"]).includes("tm:ThingModel");
  if (!isThingModel) checkHrefPresent(document);
  checkBeforeSchemas(document);
  const problem = schema?.(document, isThingModel);
  if (problem) refuse("schema", problem.place, problem.message);
  checkDocument(document);
  const tags = readingTags(document);
  const found = checkProperties(document);
  checkGroups(document, found);
  const points = {};
  const readings = {};
  for (const [name, { mapping: point, readable }] of found) {
    const text = readable ? canonical(point) : null;
    points[name] = { canonical: text, fingerprint: readable ? digest("pf1", text) : null };
    if (readable && Object.hasOwn(tags, name)) readings[name] = tags[name];
  }
  const distinct = [...new Set(Object.values(points).map((point) => point.fingerprint).filter(Boolean))].sort();
  return { isThingModel, points, fingerprint: digest("mf1", JSON.stringify(distinct)), readings };
}
