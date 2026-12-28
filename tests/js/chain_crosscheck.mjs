// Cross-check the verifier's on-chain anchor helper (sentinel/web/chain.js).
//
//   node tests/js/chain_crosscheck.mjs
//
// The tests use the same injectable contractFactory / ethersLib seams the
// browser code uses, with mocked RPC results. They cover the failure states
// required by spec 9.6: anchored, not anchored, revoked on-chain and RPC down.

import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
await import(pathToFileURL(path.join(root, "sentinel", "web", "chain.js")).href);

let assertions = 0;
function ok(condition, message) {
  assertions += 1;
  if (!condition) {
    console.error("FAIL: " + message);
    process.exit(1);
  }
}

const chain = globalThis.SentinelChain;
ok(Boolean(chain), "chain.js exposes SentinelChain");
ok(chain.REGISTRY_ABI.some((line) => line.startsWith("function status")), "ABI includes status()");

const registry = "0x" + "ab".repeat(20);
const issuer = "0x" + "cd".repeat(20);
const hashHex = "0x" + "12".repeat(32);
const config = {
  chainId: 11155111,
  rpcUrl: "https://rpc.example.invalid",
  registry,
  explorer: "https://sepolia.etherscan.io/",
};

ok(chain.normalizeConfig(config).explorer === "https://sepolia.etherscan.io", "explorer trailing slash trimmed");
ok(chain.normalizeConfig(null).chainId === 0, "missing config normalizes to chainId 0");
ok(chain.normalizeHash("12".repeat(32)) === hashHex, "bare record hash normalizes to 0x bytes32");
ok(chain.normalizeHash("0x" + "zz".repeat(32)) === null, "invalid record hash is rejected");
ok(
  chain.explorerLink(config.explorer, "tx", "0xabc") === "https://sepolia.etherscan.io/tx/0xabc",
  "explorer tx link",
);
ok(chain.explorerLink("", "tx", "0xabc") === null, "no explorer means no link");

/* ---------- readAnchor ---------- */

const missingHash = await chain.readAnchor({ config, recordHashHex: "nope" });
ok(missingHash.ok === false && missingHash.reason === "hash", "bad hash reports reason hash");

const missingConfig = await chain.readAnchor({ config: {}, recordHashHex: hashHex });
ok(missingConfig.ok === false && missingConfig.reason === "config", "missing config reports reason config");

let seenArgs = null;
const tupleFactory = ({ config: seenConfig, recordHashHex }) => {
  seenArgs = { registry: seenConfig.registry, hash: recordHashHex };
  return {
    async status(hash) {
      ok(hash === hashHex, "contract receives normalized record hash");
      return [true, false, issuer, 1766817600];
    },
  };
};
const anchoredRead = await chain.readAnchor({
  config,
  recordHashHex: "12".repeat(32),
  contractFactory: tupleFactory,
});
ok(anchoredRead.ok === true && anchoredRead.exists === true, "tuple status: exists");
ok(anchoredRead.revoked === false && anchoredRead.issuer === issuer, "tuple status: issuer");
ok(anchoredRead.timestamp === 1766817600, "tuple status: timestamp");
ok(seenArgs.registry === registry, "contract factory receives configured registry");

const namedRead = await chain.readAnchor({
  config,
  recordHashHex: hashHex,
  contractFactory: () => ({
    async status() {
      return { exists: false, revoked: false, issuer: "0x" + "0".repeat(40), timestamp: 0n };
    },
  }),
});
ok(namedRead.ok === true && namedRead.exists === false, "named status tuple also accepted");

const failingRead = await chain.readAnchor({
  config,
  recordHashHex: hashHex,
  contractFactory: () => ({
    async status() {
      throw new Error("connection refused");
    },
  }),
});
ok(failingRead.ok === false && failingRead.reason === "rpc", "RPC throw reports reason rpc");
ok(failingRead.detail.includes("connection refused"), "RPC detail keeps the error text");

const badShapeRead = await chain.readAnchor({
  config,
  recordHashHex: hashHex,
  contractFactory: () => ({
    async status() {
      return null;
    },
  }),
});
ok(badShapeRead.ok === false && badShapeRead.reason === "rpc", "unexpected status shape is an RPC failure");

const noEthers = await chain.readAnchor({ config, recordHashHex: hashHex, ethersLib: {} });
ok(noEthers.ok === false && noEthers.reason === "ethers", "missing ethers reports reason ethers");

// Default root.ethers path with a fake ethers library.
const previousEthers = globalThis.ethers;
let ethersCalls = [];
globalThis.ethers = {
  JsonRpcProvider: class {
    constructor(url) {
      ethersCalls.push(["provider", url]);
    }
  },
  Contract: class {
    constructor(address, abi, provider) {
      ethersCalls.push(["contract", address, Array.isArray(abi), Boolean(provider)]);
    }
    async status(hash) {
      ethersCalls.push(["status", hash]);
      return [true, true, issuer, 1766817601];
    }
  },
};
const ethersRead = await chain.readAnchor({ config, recordHashHex: hashHex });
globalThis.ethers = previousEthers;
ok(ethersRead.ok === true && ethersRead.revoked === true, "root.ethers path returns status");
ok(
  ethersCalls[0][0] === "provider" &&
    ethersCalls[0][1] === config.rpcUrl &&
    ethersCalls[1][0] === "contract" &&
    ethersCalls[1][1] === registry &&
    ethersCalls[1][2] === true,
  "root.ethers path uses configured RPC and registry",
);

/* ---------- buildChainRow: the four states ---------- */

const metadata = { anchor: { tx: "0x" + "aa".repeat(32) } };

const anchoredRow = chain.buildChainRow(anchoredRead, {
  config,
  recordHashHex: hashHex,
  metadata,
  signaturesValid: true,
});
ok(anchoredRow.state === "anchored" && anchoredRow.tone === "green", "anchored row is green");
ok(anchoredRow.title === "Anchored on-chain", "anchored row title");
ok(
  anchoredRow.issuer === issuer &&
    anchoredRow.issuerUrl.includes("sepolia.etherscan.io/address/"),
  "anchored row shows issuer link",
);
ok(anchoredRow.txHash === metadata.anchor.tx && anchoredRow.txUrl.endsWith(metadata.anchor.tx), "anchored row links anchor tx");
ok(anchoredRow.contractUrl.endsWith(registry), "anchored row links contract");
ok(anchoredRow.testnetNote.includes("testnet"), "anchored row carries the testnet disclaimer");

const unanchoredRead = {
  ok: true,
  exists: false,
  revoked: false,
  issuer: "0x" + "0".repeat(40),
  timestamp: 0,
};
const unanchoredRow = chain.buildChainRow(unanchoredRead, {
  config,
  recordHashHex: hashHex,
  metadata: { anchor: { tx: null } },
  signaturesValid: true,
});
ok(unanchoredRow.state === "not_anchored" && unanchoredRow.tone === "amber", "not anchored row is amber");
ok(unanchoredRow.title === "Signed but not anchored", "not anchored title when signatures pass");
const invalidUnanchoredRow = chain.buildChainRow(unanchoredRead, {
  config,
  recordHashHex: hashHex,
  metadata: null,
  signaturesValid: false,
});
ok(invalidUnanchoredRow.title === "Not anchored on-chain", "invalid copy says not anchored on-chain");
ok(invalidUnanchoredRow.tone === "amber", "not anchored row never turns green for invalid copies");

const revokedRead = { ...anchoredRead, revoked: true };
const revokedRow = chain.buildChainRow(revokedRead, {
  config,
  recordHashHex: hashHex,
  metadata,
  signaturesValid: true,
});
ok(revokedRow.state === "revoked" && revokedRow.tone === "red", "revoked row is red");
ok(revokedRow.title === "Revoked on-chain", "revoked row title");
ok(revokedRow.detail.includes("revoked"), "revoked row explains the state");

const rpcDownRow = chain.buildChainRow(failingRead, {
  config,
  recordHashHex: hashHex,
  metadata,
  signaturesValid: true,
});
ok(rpcDownRow.state === "unavailable" && rpcDownRow.tone === "amber", "RPC down row is amber, never green");
ok(rpcDownRow.title === "Anchor check unavailable", "RPC down title");
ok(rpcDownRow.detail.includes("no claim is made"), "RPC down row makes no anchor claim");

const configMissingRow = chain.buildChainRow(
  { ok: false, reason: "config", detail: "missing" },
  { config: {}, recordHashHex: hashHex },
);
ok(configMissingRow.state === "unavailable" && configMissingRow.tone === "amber", "missing config is unavailable/amber");
ok(configMissingRow.detail.includes("Chain configuration is missing"), "missing config explanation");

const ethersMissingRow = chain.buildChainRow(noEthers, { config, recordHashHex: hashHex });
ok(ethersMissingRow.state === "unavailable" && ethersMissingRow.tone === "amber", "missing ethers is unavailable/amber");
ok(ethersMissingRow.detail.includes("Signature checks above still stand"), "missing ethers keeps signature checks honest");

const hashBadRow = chain.buildChainRow(missingHash, { config, recordHashHex: "nope" });
ok(hashBadRow.state === "unavailable" && hashBadRow.tone === "amber", "bad hash is unavailable/amber");

/* ---------- combineVerdict: failure states override honestly ---------- */

const validAnchored = chain.combineVerdict({
  signaturesValid: true,
  chainRow: anchoredRow,
});
ok(validAnchored.tone === "green", "valid + anchored => green");
ok(validAnchored.title.includes("anchored on Sepolia"), "valid + anchored title");

const validUnanchored = chain.combineVerdict({
  signaturesValid: true,
  chainRow: unanchoredRow,
});
ok(validUnanchored.tone === "amber", "valid + not anchored => amber");
ok(validUnanchored.title.includes("not anchored"), "valid + not anchored title");

const validRpcDown = chain.combineVerdict({
  signaturesValid: true,
  chainRow: rpcDownRow,
});
ok(validRpcDown.tone === "amber", "valid + RPC down => amber");
ok(validRpcDown.title.includes("could not be checked"), "valid + RPC down title");

const invalidAnchored = chain.combineVerdict({
  signaturesValid: false,
  failureDetail: "Issuer signature: Record has been edited or is not from this issuer",
  chainRow: anchoredRow,
});
ok(invalidAnchored.tone === "red", "invalid + anchored => red");
ok(invalidAnchored.title === "Do not trust this presentation as shown.", "invalid title");
ok(invalidAnchored.detail.includes("Issuer signature"), "invalid detail carries failed check");

const revokedEvenIfValid = chain.combineVerdict({
  signaturesValid: true,
  chainRow: revokedRow,
});
ok(revokedEvenIfValid.tone === "red", "revoked on-chain => red");
ok(revokedEvenIfValid.eyebrow === "Revoked on-chain", "revoked eyebrow");

const revokedAndInvalid = chain.combineVerdict({
  signaturesValid: false,
  failureDetail: "bad sig",
  chainRow: revokedRow,
});
ok(revokedAndInvalid.tone === "red" && revokedAndInvalid.eyebrow === "Revoked on-chain", "revoked overrides signature failure too");

console.log(`ok  chain row: anchored / not anchored / revoked / RPC down states (${assertions} assertions)`);
