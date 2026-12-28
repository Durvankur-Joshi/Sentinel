/* Canonical JSON, browser twin of sentinel/canon.py (spec section 8.1).
 * Byte-for-byte rules: UTF-8, object keys sorted, no whitespace, no floats,
 * ASCII-only keys. Cross-checked against tests/vectors/canon_vectors.json.
 * Exported as globalThis.SentinelCanon for verify.js and the Node cross-check. */

"use strict";

(function scopeCanon(root) {
  function canon(value) {
    if (value === null) return "null";
    if (typeof value === "boolean") return value ? "true" : "false";
    if (typeof value === "number") {
      if (!Number.isInteger(value) || !Number.isSafeInteger(value)) {
        throw new Error("floats are not allowed in canonical JSON");
      }
      return JSON.stringify(value);
    }
    if (typeof value === "string") return JSON.stringify(value);
    if (Array.isArray(value)) return "[" + value.map(canon).join(",") + "]";
    if (typeof value === "object") {
      return (
        "{" +
        Object.keys(value)
          .sort()
          .map((key) => {
            if (!/^[\x00-\x7F]*$/.test(key)) throw new Error("object keys must be ASCII");
            return JSON.stringify(key) + ":" + canon(value[key]);
          })
          .join(",") +
        "}"
      );
    }
    throw new Error("unsupported type in canonical JSON: " + typeof value);
  }

  root.SentinelCanon = { canon };
})(typeof globalThis !== "undefined" ? globalThis : window);
