// Cross-check canonical JSON and ES256 between Python and Node/browser WebCrypto.
//
//   node tests/js/verify_crosscheck.mjs
//
// Set PYTHON to pick the interpreter (defaults to .venv/bin/python, then python3).
// 1. Every vector in tests/vectors/canon_vectors.json must match byte-for-byte.
// 2. A message signed by Python ES256 must verify with Node WebCrypto, and
//    tampered payloads / signature bytes must fail.
// 3. A message signed by Node WebCrypto must verify with Python ES256.
// 4. The committed presentation vector (spec 8.3) verifies in Node using the
//    real browser canon.js twin, and every tampered copy fails the right step.

import { spawnSync } from "node:child_process";
import { webcrypto } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const subtle = webcrypto.subtle;
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");

// Load the real browser twin (sentinel/web/canon.js) and use it everywhere here,
// so this cross-check exercises the exact canonical JSON the verifier page runs.
await import(pathToFileURL(path.join(root, "sentinel", "web", "canon.js")).href);
const canon = globalThis.SentinelCanon.canon;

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

// --- 4. Presentation vector (spec 8.3) across all browser verifier checks ----
const presentationVector = JSON.parse(
  readFileSync(path.join(root, "tests", "vectors", "presentation_vector.json"), "utf8"),
);
const b64u = (bytes) => Buffer.from(bytes).toString("base64url");
const sha256B64u = async (bytes) => b64u(await subtle.digest("SHA-256", bytes));
const sha256Hex = async (bytes) => Buffer.from(await subtle.digest("SHA-256", bytes)).toString("hex");
const digestOfDisclosure = async (d) => sha256B64u(encoder.encode(canon(d)));
const digestOfDisclosures = async (list) => sha256B64u(encoder.encode(canon(list)));

async function importVerifyKey(jwk) {
  return subtle.importKey(
    "jwk",
    { kty: jwk.kty, crv: jwk.crv, x: jwk.x, y: jwk.y },
    { name: "ECDSA", namedCurve: "P-256" },
    false,
    ["verify"],
  );
}

async function verifyEs256(jwk, message, signatureB64u) {
  try {
    const key = await importVerifyKey(jwk);
    const raw = Buffer.from(signatureB64u, "base64url");
    if (raw.length !== 64) return false;
    return await subtle.verify({ name: "ECDSA", hash: "SHA-256" }, key, raw, encoder.encode(message));
  } catch {
    return false;
  }
}

async function checkPresentation(body, issuerDoc, nowSeconds) {
  const payload = body.record.payload;
  const binding = body.binding;
  const keys = new Map((issuerDoc.keys || []).map((entry) => [entry.kid, entry.jwk]));
  const jwk = keys.get(payload.kid);
  const result = {};
  result.issuerKey = Boolean(jwk);
  result.issuerSignature = jwk
    ? await verifyEs256(jwk, canon(payload), body.record.signature)
    : false;
  const expiresSeconds = Date.parse(payload.expires_at) / 1000;
  result.recordExpiry = Number.isFinite(expiresSeconds) && expiresSeconds > nowSeconds;
  const sd = Array.isArray(payload._sd) ? payload._sd : [];
  const bad = [];
  for (const disclosure of body.disclosures) {
    if (!sd.includes(await digestOfDisclosure(disclosure))) bad.push(String(disclosure[1]));
  }
  result.disclosures = bad.length === 0;
  result.badDigests = bad;
  let bindingValid = false;
  if (binding.record_id !== payload.record_id) {
    bindingValid = false;
  } else if (binding.iat > nowSeconds || binding.exp < nowSeconds) {
    bindingValid = false;
  } else if (binding.sdh !== (await digestOfDisclosures(body.disclosures))) {
    bindingValid = false;
  } else {
    const message = canon({
      aud: binding.aud,
      exp: binding.exp,
      iat: binding.iat,
      nonce: binding.nonce,
      record_id: binding.record_id,
      sdh: binding.sdh,
    });
    bindingValid = await verifyEs256(payload.cnf, message, binding.sig);
  }
  result.holderBinding = bindingValid;
  result.valid =
    result.issuerKey &&
    result.issuerSignature &&
    result.recordExpiry &&
    result.disclosures &&
    result.holderBinding;
  return result;
}

const pv = presentationVector;
const pbody = pv.body;
const ppayload = pbody.record.payload;
const ppub = pv.issuer_document.keys[0];
const vectorNow = 1796140000; // between binding iat and exp, before record expiry
const clone = () => JSON.parse(JSON.stringify(pbody));

// kid derivation matches Python: b64u(sha256(canon(jwk)))[:16].
const derivedKid = (await sha256B64u(encoder.encode(canon(ppub.jwk)))).slice(0, 16);
check(derivedKid === ppub.kid, "presentation vector: issuer kid matches kid_of(jwk)");
check(ppayload.kid === ppub.kid, "presentation vector: payload names the issuer kid");

// Digests, sdh, hidden count, record hash and binding message bytes.
for (const disclosure of pbody.disclosures) {
  const digest = await digestOfDisclosure(disclosure);
  check(ppayload._sd.includes(digest), `presentation vector: ${disclosure[1]} digest in _sd`);
  check(
    digest === pv.expected.disclosure_digests[disclosure[1]],
    `presentation vector: ${disclosure[1]} digest matches Python`,
  );
}
check(
  (await digestOfDisclosures(pbody.disclosures)) === pv.expected.sdh,
  "presentation vector: sdh matches Python",
);
check(
  pbody.binding.sdh === pv.expected.sdh,
  "presentation vector: binding sdh equals digest of disclosures",
);
check(
  ppayload._sd.length - pbody.disclosures.length === pv.expected.hidden_digest_count,
  "presentation vector: hidden digest count matches",
);
check(
  (await sha256Hex(encoder.encode(canon({ payload: ppayload, signature: pbody.record.signature })))) ===
    pv.expected.record_hash,
  "presentation vector: record_hash matches Python",
);
const bindingBytes = canon({
  aud: pbody.binding.aud,
  exp: pbody.binding.exp,
  iat: pbody.binding.iat,
  nonce: pbody.binding.nonce,
  record_id: pbody.binding.record_id,
  sdh: pbody.binding.sdh,
});
check(
  Buffer.from(bindingBytes, "utf8").toString("hex") === pv.expected.binding_message_hex,
  "presentation vector: binding message bytes match Python",
);

const good = await checkPresentation(pbody, pv.issuer_document, vectorNow);
check(good.valid === true, "presentation vector: genuine presentation passes every step");

// Edited payload fails the issuer signature.
const edited = clone();
edited.record.payload.issuer = "evil-issuer";
const editedResult = await checkPresentation(edited, pv.issuer_document, vectorNow);
check(editedResult.valid === false && editedResult.issuerSignature === false,
  "presentation vector: edited payload fails issuer signature");

// Tampered issuer signature byte fails.
const badIssuerSig = clone();
const sigBytes = Buffer.from(badIssuerSig.record.signature, "base64url");
sigBytes[3] ^= 0x01;
badIssuerSig.record.signature = sigBytes.toString("base64url");
const badIssuerSigResult = await checkPresentation(badIssuerSig, pv.issuer_document, vectorNow);
check(badIssuerSigResult.valid === false && badIssuerSigResult.issuerSignature === false,
  "presentation vector: tampered issuer signature fails");

// Unknown kid fails the key lookup.
const unknownKid = clone();
unknownKid.record.payload.kid = "0000000000000000";
const unknownKidResult = await checkPresentation(unknownKid, pv.issuer_document, vectorNow);
check(unknownKidResult.valid === false && unknownKidResult.issuerKey === false,
  "presentation vector: unknown kid fails issuer key lookup");

// Swapped revealed value fails the disclosure digest check.
const swapped = clone();
swapped.disclosures[0][2][0].level = 9;
const swappedResult = await checkPresentation(swapped, pv.issuer_document, vectorNow);
check(
  swappedResult.valid === false &&
    swappedResult.disclosures === false &&
    swappedResult.badDigests.includes("skills"),
  "presentation vector: swapped disclosure value fails the digest check",
);

// Dropping a disclosure changes sdh, so holder binding fails.
const dropped = clone();
dropped.disclosures = dropped.disclosures.filter((d) => d[1] === "name");
const droppedResult = await checkPresentation(dropped, pv.issuer_document, vectorNow);
check(droppedResult.valid === false && droppedResult.holderBinding === false,
  "presentation vector: dropped disclosure fails sdh/binding");

// Different audience fails the holder signature.
const otherAudience = clone();
otherAudience.binding.aud = "employer:other";
const otherAudienceResult = await checkPresentation(otherAudience, pv.issuer_document, vectorNow);
check(otherAudienceResult.valid === false && otherAudienceResult.holderBinding === false,
  "presentation vector: different audience fails holder binding");

// Outside the time window fails holder binding.
const expiredResult = await checkPresentation(pbody, pv.issuer_document, pbody.binding.exp + 1);
check(expiredResult.valid === false && expiredResult.holderBinding === false,
  "presentation vector: expired presentation fails holder binding");

// Tampered holder signature fails.
const badBindingSig = clone();
const holderSigBytes = Buffer.from(badBindingSig.binding.sig, "base64url");
holderSigBytes[5] ^= 0x01;
badBindingSig.binding.sig = holderSigBytes.toString("base64url");
const badBindingSigResult = await checkPresentation(badBindingSig, pv.issuer_document, vectorNow);
check(badBindingSigResult.valid === false && badBindingSigResult.holderBinding === false,
  "presentation vector: tampered holder signature fails");

console.log(
  `ok  presentation vector: ${pbody.disclosures.length} revealed fields, ` +
    `${pv.expected.hidden_digest_count} hidden digests, all tamper cases rejected`,
);
