// Computes the multiplier cases of the shared vectors without the Python package, and refuses the
// multipliers that must be refused. Node.js only, no packages: node tests/check-multipliers.mjs
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";

const FIELD = "modpoll:multiplier";
const read = (name) =>
  JSON.parse(readFileSync(new URL(`fixtures/${name}`, import.meta.url), "utf8"));

/** The canonical plain decimal of a multiplier, or null when the format refuses it. */
function multiplierText(value) {
  if (typeof value === "number") {
    if (Math.abs(value) > Number.MAX_SAFE_INTEGER) return null;
    value = String(value); // the shortest decimal that gives the same double
  }
  const match = /^([+-]?)([0-9]*)(?:\.([0-9]*))?(?:[eE]([+-]?[0-9]+))?$/.exec(value);
  if (!match || !(match[2] || match[3])) return null;
  const [, sign, whole, fraction = "", power = "0"] = match;
  const written = (whole + fraction).replace(/^0+/, "");
  const digits = written.replace(/0+$/, "");
  if (!digits) return "0";
  if (digits.length > 15) return null;
  // The value is 0.<digits> times ten to the power of point.
  const point = Number(power) + written.length - fraction.length;
  if (!((point > -30 && point <= 30) || (point === 31 && digits === "1"))) return null;
  const text =
    point <= 0
      ? `0.${"0".repeat(-point)}${digits}`
      : point >= digits.length
        ? digits.padEnd(point, "0")
        : `${digits.slice(0, point)}.${digits.slice(point)}`;
  return sign === "-" ? `-${text}` : text;
}

/** The canonical text of a scaled numeric point, whose Form has no other extension. */
function canonicalText(property) {
  const form = property.forms[0];
  const point = {
    type: property.type,
    "modv:entity": form["modv:entity"],
    "modv:address": form["modv:address"],
    "modv:quantity": form["modv:quantity"] ?? 1,
    "modv:type": form["modv:type"],
    "modv:mostSignificantByte": form["modv:mostSignificantByte"] ?? true,
    "modv:mostSignificantWord": form["modv:mostSignificantWord"] ?? true,
    [FIELD]: multiplierText(form[FIELD]),
  };
  return JSON.stringify(Object.fromEntries(Object.keys(point).sort().map((key) => [key, point[key]])));
}

let accepted = 0;
for (const file of ["modsim", "conformance", "edge-cases"]) {
  const vectors = read(`${file}.fingerprints.json`);
  for (const [name, property] of Object.entries(read(vectors.model).properties)) {
    if (!(FIELD in property.forms[0])) continue;
    const text = canonicalText(property);
    assert.equal(text, vectors.points[name].canonical, name);
    const digest = createHash("sha256").update(text, "utf8").digest("hex");
    assert.equal(`pf1:${digest}`, vectors.points[name].fingerprint, name);
    accepted += 1;
  }
}

let refused = 0;
for (const { rule, patch } of read("conformance.rejections.json").vectors) {
  if (!rule.startsWith("multiplier-")) continue;
  assert.equal(multiplierText(patch[0].value), null, `${rule}: ${patch[0].value}`);
  refused += 1;
}

assert.ok(accepted >= 31 && refused >= 16, `only ${accepted} accepted and ${refused} refused cases`);
console.log(`multipliers: ${accepted} accepted and ${refused} refused cases agree`);
