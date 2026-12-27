// Cross-check canonical JSON and ES256 between Python and Node/browser WebCrypto.
//
//   node tests/js/verify_crosscheck.mjs
//
// Set PYTHON to pick the interpreter (defaults to .venv/bin/python, then python3).
// 1. Every vector in tests/vectors/canon_vectors.json must match byte-for-byte.
// 2. A message signed by Python ES256 must verify with Node WebCrypto, and
//    tampered payloads / signature bytes must fail.
// 3. A message signed by Node WebCrypto must verify with Python ES256.

import { spawnSync } from "node:child_process";
import { webcrypto } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const subtle = webcrypto.subtle;
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");

// Canonical JSON, browser twin of sentinel/canon.py (spec section 8.1).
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

let checks = 0;
function check(condition, message) {
  checks += 1;
  if (!condition) {
    console.error("FAIL: " + message);
    process.exit(1);
  }
}

function pythonBin() {
  if (process.env.PYTHON) return process.env.PYTHON;
  const venvPython = path.join(root, ".venv", "bin", "python");
  if (existsSync(venvPython)) return venvPython;
  return "python3";
}

function callBridge(command, payload) {
  const result = spawnSync(
    pythonBin(),
    [path.join(root, "tests", "js", "py_bridge.py"), command],
    { input: JSON.stringify(payload), encoding: "utf8", cwd: root },
  );
  if (result.error) throw result.error;
  if (result.status !== 0) {
    throw new Error(`python bridge ${command} failed (${result.status}): ${result.stderr}`);
  }
  return JSON.parse(result.stdout);
}

function expectThrow(fn, message) {
  let threw = false;
  try {
    fn();
  } catch {
    threw = true;
  }
  check(threw, message);
}

// --- 1. Shared canonical JSON vectors ---------------------------------------
const vectorFile = JSON.parse(
  readFileSync(path.join(root, "tests", "vectors", "canon_vectors.json"), "utf8"),
);
const vectors = new Map(vectorFile.vectors.map((v) => [v.name, v]));
for (const vector of vectorFile.vectors) {
  const actualHex = Buffer.from(canon(vector.input), "utf8").toString("hex");
  check(actualHex === vector.expected_hex, `canon vector "${vector.name}" matches expected hex`);
}
console.log(`ok  canon vectors: ${vectorFile.vectors.length} passed in Node`);

expectThrow(() => canon({ x: 1.5 }), "JS canon rejects floats");
expectThrow(() => canon({ "ключ": 1 }), "JS canon rejects non-ASCII keys");
expectThrow(() => canon({ x: 2 ** 53 }), "JS canon rejects integers outside the safe range");

// --- 2 & 3. Python <-> Node WebCrypto ES256 cross-check ---------------------
const signNames = ["signing_payload_like", "hindi_text", "nested_objects"];
const encoder = new TextEncoder();
for (const name of signNames) {
  const payload = vectors.get(name).input;
  const message = encoder.encode(canon(payload));

  // Python signs -> Node WebCrypto verifies.
  const signed = callBridge("sign", { payload });
  check(
    Buffer.from(canon(payload), "utf8").toString("hex") === signed.message_hex,
    `${name}: Python and Node canonical bytes agree`,
  );
  const publicKey = await subtle.importKey(
    "jwk",
    signed.jwk,
    { name: "ECDSA", namedCurve: "P-256" },
    false,
    ["verify"],
  );
  const rawSignature = Buffer.from(signed.signature, "base64url");
  check(rawSignature.length === 64, `${name}: Python signature is raw 64-byte r||s`);
  const verified = await subtle.verify(
    { name: "ECDSA", hash: "SHA-256" },
    publicKey,
    rawSignature,
    message,
  );
  check(verified === true, `${name}: Python-signed message verifies in Node WebCrypto`);

  // Tampered payload fails.
  const tampered = JSON.parse(JSON.stringify(payload));
  if (Array.isArray(tampered)) tampered.push("tampered");
  else tampered.tampered = "yes";
  const tamperedOk = await subtle.verify(
    { name: "ECDSA", hash: "SHA-256" },
    publicKey,
    rawSignature,
    encoder.encode(canon(tampered)),
  );
  check(tamperedOk === false, `${name}: tampered payload fails in Node WebCrypto`);

  // Tampered signature byte fails.
  const badSignature = Uint8Array.from(rawSignature);
  badSignature[10] ^= 0x01;
  const badSigOk = await subtle.verify(
    { name: "ECDSA", hash: "SHA-256" },
    publicKey,
    badSignature,
    message,
  );
  check(badSigOk === false, `${name}: tampered signature fails in Node WebCrypto`);

  // Node WebCrypto signs -> Python verifies.
  const keyPair = await subtle.generateKey(
    { name: "ECDSA", namedCurve: "P-256" },
    true,
    ["sign", "verify"],
  );
  const exported = await subtle.exportKey("jwk", keyPair.publicKey);
  const jwk = { kty: exported.kty, crv: exported.crv, x: exported.x, y: exported.y };
  const nodeSignature = await subtle.sign(
    { name: "ECDSA", hash: "SHA-256" },
    keyPair.privateKey,
    message,
  );
  check(nodeSignature.byteLength === 64, `${name}: WebCrypto signature is raw 64-byte r||s`);
  const nodeSignatureB64 = Buffer.from(nodeSignature).toString("base64url");
  const pyVerified = callBridge("verify", { jwk, payload, signature: nodeSignatureB64 });
  check(pyVerified.ok === true, `${name}: Node WebCrypto signature verifies in Python`);
  const pyTampered = callBridge("verify", {
    jwk,
    payload: tampered,
    signature: nodeSignatureB64,
  });
  check(pyTampered.ok === false, `${name}: Node WebCrypto signature over tampered payload fails in Python`);
}
console.log(
  `ok  ES256 cross-check: ${signNames.length} payloads verified Python->Node and Node->Python`,
);
console.log(`all cross-checks passed (${checks} assertions)`);
