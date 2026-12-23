// Runs the shared vectors of tests/fixtures without the Python package:
//   node tests/js-checker/check.mjs              Node.js only; vectors that need a JSON Schema are listed
//   node tests/js-checker/check.mjs --schemas    also the JSON Schemas (npm ci in tests/js-checker first)
// --fixtures DIR reads the vectors from another directory.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { isDeepStrictEqual, parseArgs } from "node:util";
import { result, scale } from "./decimal.mjs";
import { parse } from "./json.mjs";
import { check, Refusal } from "./model.mjs";

const { values: options } = parseArgs({ options: { schemas: { type: "boolean" }, fixtures: { type: "string" } } });
const directory = resolve(options.fixtures ?? fileURLToPath(new URL("../fixtures", import.meta.url)));
const text = (name) => readFileSync(resolve(directory, name), "utf8");
const read = (name) => parse(text(name));
const plainly = (value) => JSON.parse(JSON.stringify(value));

const schema = options.schemas ? (await import("./schemas.mjs")).schemaCheck() : null;

/** The model of a document that every rule accepts. */
const load = (document) => check(document, { schema });

/** The refusal of a document, or null when it is accepted. */
function refusal(document) {
  try {
    load(document);
    return null;
  } catch (error) {
    if (error instanceof Refusal) return error;
    throw error;
  }
}

/** A fresh copy of the model with the JSON Patch (RFC 6902: add, replace, remove) applied. */
function patched(name, patch) {
  const document = read(name);
  for (const { op, path, value } of patch) {
    const tokens = path.split("/").slice(1).map((token) => token.replaceAll("~1", "/").replaceAll("~0", "~"));
    const last = tokens.pop();
    let node = document;
    for (const token of tokens) node = node?.[token];
    if (node === null || typeof node !== "object") throw new Error(`no such place: ${path}`);
    if (op !== "add" && op !== "replace" && op !== "remove") throw new Error(`unknown operation ${op}`);
    if (op !== "add" && !Object.hasOwn(node, last)) throw new Error(`no such place: ${path}`);
    if (Array.isArray(node)) {
      node.splice(Number(last), op === "add" ? 0 : 1, ...(op === "remove" ? [] : [value]));
    } else if (op === "remove") delete node[last];
    else node[last] = value;
  }
  return document;
}

const failures = [];
const expect = (actual, expected, what) => {
  if (!isDeepStrictEqual(actual, expected)) failures.push(`${what}: got ${JSON.stringify(actual)}, expected ${JSON.stringify(expected)}`);
};
const only = (object, keys, what) => {
  for (const key of Object.keys(object)) if (!keys.includes(key)) failures.push(`${what}: unknown key ${key}`);
};
/** Runs one vector; an error is a failure of that vector. */
const vector = (what, run) => {
  try {
    return run();
  } catch (error) {
    failures.push(`${what}: ${error.message}`);
    return undefined;
  }
};
const report = (file, checked, total, note = "") => {
  if (!total) failures.push(`${file}: no vectors`);
  console.log(`${file}: ${checked} of ${total} vectors checked${note}`);
};

for (const set of ["modsim", "conformance", "edge-cases"]) {
  const file = `${set}.fingerprints.json`;
  vector(file, () => {
    const vectors = read(file);
    only(vectors, ["model", "version", "fingerprint", "points"], file);
    expect(vectors.version ?? "pf1+mf1", "pf1+mf1", `${file} version`);
    const model = load(read(vectors.model));
    const names = Object.keys(vectors.points);
    expect(Object.keys(model.points).sort(), [...names].sort(), `${file} points`);
    for (const name of names) {
      const point = vectors.points[name];
      expect(model.points[name], point === null ? { canonical: null, fingerprint: null } : plainly(point), `${file} ${name}`);
    }
    expect(model.fingerprint, vectors.fingerprint, `${file} model`);
    report(file, names.length, names.length, " (points), and the model fingerprint");
  });
}

{
  const file = "conformance.rejections.json";
  vector(file, () => {
    const vectors = read(file);
    only(vectors, ["model", "vectors"], file);
    vector(`${file} unchanged model`, () => load(read(vectors.model)));
    let checked = 0;
    let deferred = 0;
    for (const [index, entry] of vectors.vectors.entries()) {
      const what = `${file} #${index} ${entry.rule}`;
      vector(what, () => {
        only(entry, ["rule", "patch", "field"], what);
        const document = patched(vectors.model, entry.patch);
        // Without the schemas, the vectors of the rule "schema" cannot be checked.
        if (!schema && entry.rule === "schema") return void (deferred += 1);
        const found = refusal(document);
        if (!found) return void failures.push(`${what}: accepted`);
        expect(found.rule, entry.rule, `${what} rule (${found.message})`);
        if (entry.field !== undefined) expect(found.place, entry.field, `${what} field`);
        checked += 1;
      });
    }
    report(file, checked, vectors.vectors.length, deferred ? `; ${deferred} need the JSON Schemas (--schemas)` : "");
  });
}

{
  const file = "conformance.acceptances.json";
  vector(file, () => {
    const vectors = read(file);
    only(vectors, ["model", "fingerprints", "vectors"], file);
    const base = read(vectors.fingerprints);
    let checked = 0;
    for (const entry of vectors.vectors) {
      const what = `${file} ${entry.case}`;
      vector(what, () => {
        only(entry, ["case", "patch", "points", "fingerprint", "readings"], what);
        const model = load(patched(vectors.model, entry.patch));
        const fingerprints = Object.fromEntries(Object.entries(base.points).map(([name, point]) => [name, point?.fingerprint ?? null]));
        Object.assign(fingerprints, entry.points);
        expect(
          Object.fromEntries(Object.entries(model.points).map(([name, point]) => [name, point.fingerprint])),
          { ...fingerprints },
          `${what} points`,
        );
        expect(model.fingerprint, entry.fingerprint ?? base.fingerprint, `${what} model`);
        expect(model.readings, plainly(entry.readings ?? {}), `${what} readings`);
        checked += 1;
      });
    }
    report(file, checked, vectors.vectors.length);
  });
}

{
  const file = "value-offset.values.json";
  vector(file, () => {
    const vectors = read(file);
    only(vectors, ["description", "vectors"], file);
    let checked = 0;
    let values = 0;
    for (const [index, entry] of vectors.vectors.entries()) {
      const what = `${file} #${index}`;
      vector(what, () => {
        only(entry, ["type", "multiplier", "offset", "values"], what);
        const [multiplier, offset] = [entry.multiplier, entry.offset].map((written) => {
          if (written === null) return null;
          const { text: decimal, refusal: reason } = scale(written);
          if (reason) throw new Error(`refused ${written}: ${reason}`);
          return decimal;
        });
        if (!entry.values.length) throw new Error("no values");
        for (const [raw, expected] of entry.values) {
          expect(result(entry.type, raw, multiplier, offset), expected, `${what} raw ${raw}`);
          values += 1;
        }
        checked += 1;
      });
    }
    report(file, checked, vectors.vectors.length, ` (${values} values)`);
  });
}

if (failures.length) {
  console.error(failures.join("\n"));
  console.error(`${failures.length} failures`);
  process.exitCode = 1;
}
