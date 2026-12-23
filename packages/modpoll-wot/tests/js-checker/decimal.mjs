// Decimal numbers of the format: multipliers, offsets and the exact results they give.
const DECIMAL = /^([+-]?)([0-9]*)(?:\.([0-9]*))?(?:[eE]([+-]?[0-9]+))?$/;

/** The sign, significant digits and decimal point of a decimal: value = 0.<digits> * 10^point. */
function split(text) {
  const match = DECIMAL.exec(text);
  if (!match || !(match[2] || match[3])) return null;
  const [, sign, whole, fraction = "", power = "0"] = match;
  const written = (whole + fraction).replace(/^0+/, "");
  const digits = written.replace(/0+$/, "");
  const point = Number(power) + written.length - fraction.length;
  return { negative: sign === "-" && digits !== "", digits, point };
}

/** The plain decimal: no exponent, plus sign or superfluous zeros, and no sign for zero. */
function plain({ negative, digits, point }) {
  if (!digits) return "0";
  const text =
    point <= 0
      ? `0.${"0".repeat(-point)}${digits}`
      : point >= digits.length
        ? digits.padEnd(point, "0")
        : `${digits.slice(0, point)}.${digits.slice(point)}`;
  return negative ? `-${text}` : text;
}

/** {text} of a multiplier or offset, or {refusal} with "number", "text", "digits" or "range". */
export function scale(value) {
  if (typeof value === "number") {
    if (Math.abs(value) > Number.MAX_SAFE_INTEGER) return { refusal: "number" };
    value = String(value); // the shortest decimal that gives the same double
  }
  const parts = typeof value === "string" ? split(value) : null;
  if (!parts) return { refusal: "text" };
  const { digits, point } = parts;
  if (!digits) return { text: "0" };
  if (digits.length > 15) return { refusal: "digits" };
  // From 1e-30 (point -29) to 1e30 (point 31, the digit 1 alone).
  if (!(point >= -29 && (point <= 30 || (point === 31 && digits === "1")))) return { refusal: "range" };
  return { text: plain(parts) };
}

export const isIntegral = (text) => !text.includes(".");

const exact = (text) => {
  const [whole, fraction = ""] = text.split(".");
  return { units: BigInt(whole + fraction), places: fraction.length };
};

/**
 * raw * multiplier + offset as a plain decimal. The multiplier and offset are texts from scale(), or
 * null. Integer raw types are exact; float raw types give the shortest decimal of the double.
 */
export function result(type, raw, multiplier, offset) {
  if (type === "xsd:float" || type === "xsd:double") {
    let value = Number(raw) * Number(multiplier ?? 1);
    if (offset !== null && offset !== "0") value += Number(offset);
    if (!Number.isFinite(value)) return String(value);
    return plain(split(String(value)));
  }
  const factor = exact(multiplier ?? "1");
  const added = exact(offset ?? "0");
  const places = Math.max(factor.places, added.places);
  const units =
    BigInt(raw) * factor.units * 10n ** BigInt(places - factor.places) +
    added.units * 10n ** BigInt(places - added.places);
  const magnitude = String(units < 0n ? -units : units).padStart(places + 1, "0");
  const text = places ? `${magnitude.slice(0, -places)}.${magnitude.slice(-places)}` : magnitude;
  return plain(split(units < 0n ? `-${text}` : text));
}
