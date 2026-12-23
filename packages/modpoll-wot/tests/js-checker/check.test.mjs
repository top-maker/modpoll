// A vector that was changed on purpose must make the check fail.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { cpSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const script = fileURLToPath(new URL("check.mjs", import.meta.url));
const fixtures = fileURLToPath(new URL("../fixtures", import.meta.url));

/** Runs the check on a copy of the vectors, after `change` edited one file of it. */
function run(file, change) {
  const directory = mkdtempSync(join(tmpdir(), "js-checker-"));
  try {
    cpSync(fixtures, directory, { recursive: true });
    if (file) {
      const vectors = JSON.parse(readFileSync(join(directory, file), "utf8"));
      change(vectors);
      writeFileSync(join(directory, file), JSON.stringify(vectors));
    }
    return spawnSync(process.execPath, [script, "--fixtures", directory], { encoding: "utf8" });
  } finally {
    rmSync(directory, { recursive: true, force: true });
  }
}

test("the unchanged vectors pass", () => {
  const { status, stderr } = run();
  assert.equal(status, 0, stderr);
});

const REJECTIONS = "conformance.rejections.json";
const ACCEPTANCES = "conformance.acceptances.json";
const rule = (vectors, name) => vectors.vectors.find((vector) => vector.rule === name);
const otherDigit = (text) => text.slice(0, -1) + (text.endsWith("0") ? "1" : "0");

const changes = [
  ["a point fingerprint", "modsim.fingerprints.json", (v) => {
    const point = Object.values(v.points)[0];
    point.fingerprint = otherDigit(point.fingerprint);
  }],
  ["a canonical text", "conformance.fingerprints.json", (v) => (Object.values(v.points)[0].canonical += " ")],
  ["a model fingerprint", "edge-cases.fingerprints.json", (v) => (v.fingerprint = otherDigit(v.fingerprint))],
  ["a missing point", "edge-cases.fingerprints.json", (v) => delete v.points.write_only],
  ["an unknown rule", REJECTIONS, (v) => (v.vectors[0].rule = "no-such-rule")],
  ["the rule of another refusal", REJECTIONS, (v) => (rule(v, "span").rule = "codec")],
  ["a field", REJECTIONS, (v) => (v.vectors.find((vector) => vector.field).field += "x")],
  ["a rejection that is accepted", REJECTIONS, (v) => (v.vectors[0].patch = [])],
  ["a patch that cannot be applied", REJECTIONS, (v) => (v.vectors[0].patch[0].path = "/nowhere/at/all")],
  ["an unknown key", REJECTIONS, (v) => (v.vectors[0].skip = true)],
  ["no vectors", REJECTIONS, (v) => (v.vectors = [])],
  ["an accepted fingerprint", ACCEPTANCES, (v) => (v.vectors[0].fingerprint = "mf1:0")],
  ["an acceptance that is refused", ACCEPTANCES, (v) => v.vectors[0].patch.push({ op: "add", path: "/actions", value: { reset: {} } })],
  ["a reading tag", ACCEPTANCES, (v) => (v.vectors[0].readings = { u32_be: { reading: "x", group: null, channel: null } })],
  ["a result of a raw value", "value-offset.values.json", (v) => (v.vectors[0].values[0][1] += "1")],
];

for (const [name, file, change] of changes) {
  test(`fails on ${name}`, () => {
    const { status, stderr } = run(file, change);
    assert.equal(status, 1, stderr);
    assert.match(stderr, /failures$/m);
  });
}
