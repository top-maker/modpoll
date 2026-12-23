// A strict JSON reader that keeps what JSON.parse drops: duplicate keys are refused, and it
// remembers which numbers were written with a fraction or an exponent. Numbers are otherwise the
// doubles that JSON.parse returns.
const MAX_BYTES = 1024 * 1024;
const MAX_DEPTH = 64;
const TOKEN = /[ \t\r\n]*("(?:[^"\\\u0000-\u001f]|\\["\\/bfnrt]|\\u[0-9a-fA-F]{4})*"|-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?|true|false|null|[{}[\]:,])/y;

const floats = new WeakMap(); // container -> keys whose number was not written as an integer

export const writtenAsFloat = (container, key) => floats.get(container)?.has(String(key)) ?? false;

export function parse(text) {
  if (Buffer.byteLength(text) > MAX_BYTES) throw new SyntaxError("larger than 1 MiB");
  let position = 0;
  const next = () => {
    TOKEN.lastIndex = position;
    const match = TOKEN.exec(text);
    if (!match) throw new SyntaxError(`invalid JSON at position ${position}`);
    position = TOKEN.lastIndex;
    return match[1];
  };
  function value(token, depth, container, key) {
    if (token === "{" || token === "[") {
      if (depth >= MAX_DEPTH) throw new SyntaxError("nesting deeper than 64 levels");
      return token === "{" ? object(depth + 1) : array(depth + 1);
    }
    if (/^[}\]:,]$/.test(token)) throw new SyntaxError(`unexpected ${token}`);
    const result = JSON.parse(token);
    if (typeof result === "number") {
      if (!Number.isFinite(result)) throw new SyntaxError("number outside the range of a double");
      if (/[.eE]/.test(token) && container) {
        if (!floats.has(container)) floats.set(container, new Set());
        floats.get(container).add(String(key));
      }
    }
    return result;
  }
  function object(depth) {
    const result = Object.create(null);
    let token = next();
    if (token === "}") return result;
    for (;;) {
      if (token[0] !== '"') throw new SyntaxError("expected a key");
      const key = JSON.parse(token);
      if (key in result) throw new SyntaxError(`duplicate JSON key ${key}`);
      if (next() !== ":") throw new SyntaxError("expected ':'");
      result[key] = value(next(), depth, result, key);
      token = next();
      if (token === "}") return result;
      if (token !== ",") throw new SyntaxError("expected ','");
      token = next();
    }
  }
  function array(depth) {
    const result = [];
    let token = next();
    if (token === "]") return result;
    for (;;) {
      result.push(value(token, depth, result, result.length));
      token = next();
      if (token === "]") return result;
      if (token !== ",") throw new SyntaxError("expected ','");
      token = next();
    }
  }
  const result = value(next(), 0);
  if (!/^[ \t\r\n]*$/.test(text.slice(position))) throw new SyntaxError("text after the document");
  return result;
}
