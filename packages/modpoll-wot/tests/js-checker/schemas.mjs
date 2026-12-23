// The published JSON Schemas of the package, checked with Ajv (the only package of this checker).
import Ajv from "ajv";
import { readFileSync } from "node:fs";

const read = (name) => JSON.parse(readFileSync(new URL(`../../modpoll_wot/schemas/${name}.json`, import.meta.url), "utf8"));

export function schemaCheck() {
  const ajv = new Ajv({ strict: false, validateFormats: false, logger: false });
  const td = ajv.compile(read("td-1.1"));
  const tm = ajv.compile(read("tm-1.1"));
  const modbus = ajv.compile(read("modbus-binding"));
  const acquisition = ajv.compile(read("acquisition-1.0"));
  /** The place and message of the first problem that a schema finds, or null. */
  return (document, isThingModel) => {
    // Ajv expects ordinary objects.
    const value = JSON.parse(JSON.stringify(document));
    for (const validate of isThingModel ? [tm, acquisition] : [td, modbus, acquisition]) {
      if (!validate(value)) return { place: validate.errors[0].instancePath, message: validate.errors[0].message };
    }
    return null;
  };
}
