/* Sentinel chain helpers — read-only Sepolia anchor checks and verdict wording.
 *
 * Used by the verifier page (/v/{id}) and the operator page (/issue).
 * Reads go through ethers v6 (pinned CDN build) to the configured public RPC.
 * This file has no DOM dependency, so tests/js/verify_crosscheck.mjs can load
 * it in Node with mocked contracts to cover anchored / not anchored /
 * revoked on-chain / RPC down.
 */

"use strict";

(function scopeChain(root) {
  const REGISTRY_ABI = [
    "function status(bytes32 recordHash) view returns (bool exists, bool revoked, address issuer, uint64 timestamp)",
    "function anchor(bytes32 recordHash)",
    "function revoke(bytes32 recordHash)",
  ];

  const TESTNET_NOTE =
    "Sepolia is a testnet demo of the mechanism, not production-grade trust.";

  function normalizeConfig(config) {
    const raw = config && typeof config === "object" ? config : {};
    const chainId = Number(raw.chainId);
    return {
      chainId: Number.isInteger(chainId) ? chainId : 0,
      rpcUrl: typeof raw.rpcUrl === "string" ? raw.rpcUrl.trim() : "",
      registry: typeof raw.registry === "string" ? raw.registry.trim() : "",
      explorer: typeof raw.explorer === "string" ? raw.explorer.trim().replace(/\/+$/, "") : "",
    };
  }

  function normalizeHash(value) {
    if (typeof value !== "string") return null;
    const hex = value.trim().toLowerCase().replace(/^0x/, "");
    if (!/^[0-9a-f]{64}$/.test(hex)) return null;
    return "0x" + hex;
  }

  function explorerLink(explorer, kind, value) {
    const base = typeof explorer === "string" ? explorer.trim().replace(/\/+$/, "") : "";
    if (!base || typeof value !== "string" || !value) return null;
    return `${base}/${kind}/${value}`;
  }

  function formatTime(seconds) {
    const number = Number(seconds);
    if (!Number.isFinite(number) || number <= 0) return "an unknown time";
    return new Date(number * 1000).toLocaleString();
  }

  async function readAnchor(options) {
    const opts = options || {};
    const config = normalizeConfig(opts.config);
    const recordHashHex = normalizeHash(opts.recordHashHex);
    if (!recordHashHex) {
      return { ok: false, reason: "hash", detail: "record hash is not a 32-byte hex value" };
    }
    if (!config.rpcUrl || !config.registry) {
      return {
        ok: false,
        reason: "config",
        detail: "Chain configuration is missing (rpcUrl/registry). Set them in sentinel/web/config.json or .env.",
      };
    }
    let contract = null;
    if (typeof opts.contractFactory === "function") {
      contract = opts.contractFactory({ config, recordHashHex });
    } else {
      const ethersLib = opts.ethersLib || root.ethers;
      if (!ethersLib || typeof ethersLib.JsonRpcProvider !== "function") {
        return {
          ok: false,
          reason: "ethers",
          detail: "ethers.js did not load, so the anchor could not be read from Sepolia.",
        };
      }
      try {
        const provider = new ethersLib.JsonRpcProvider(config.rpcUrl);
        contract = new ethersLib.Contract(config.registry, REGISTRY_ABI, provider);
      } catch (error) {
        return { ok: false, reason: "rpc", detail: String((error && error.message) || error) };
      }
    }
    try {
      const tuple = await contract.status(recordHashHex);
      let exists;
      let revoked;
      let issuer;
      let timestamp;
      if (Array.isArray(tuple)) {
        [exists, revoked, issuer, timestamp] = tuple;
      } else if (tuple && typeof tuple === "object") {
        ({ exists, revoked, issuer, timestamp } = tuple);
      } else {
        throw new Error("unexpected status() result");
      }
      return {
        ok: true,
        exists: Boolean(exists),
        revoked: Boolean(revoked),
        issuer: String(issuer),
        timestamp: Number(timestamp),
      };
    } catch (error) {
      return { ok: false, reason: "rpc", detail: String((error && error.message) || error) };
    }
  }

  function buildChainRow(result, options) {
    const opts = options || {};
    const config = normalizeConfig(opts.config);
    const recordHashHex = normalizeHash(opts.recordHashHex) || String(opts.recordHashHex || "");
    const metadataAnchor =
      opts.metadata && opts.metadata.anchor && typeof opts.metadata.anchor === "object"
        ? opts.metadata.anchor
        : {};
    const txHash =
      typeof metadataAnchor.tx === "string" && /^0x[0-9a-fA-F]{64}$/.test(metadataAnchor.tx)
        ? metadataAnchor.tx
        : null;
    const base = {
      contractAddress: config.registry,
      contractUrl: explorerLink(config.explorer, "address", config.registry),
      recordHash: recordHashHex,
      explorer: config.explorer,
      testnetNote: TESTNET_NOTE,
    };

    if (!result || !result.ok) {
      let detail = "The Sepolia RPC could not be reached; no claim is made about the anchor.";
      if (result && result.reason === "config") {
        detail =
          "Chain configuration is missing. Set rpcUrl and registry in sentinel/web/config.json or .env.";
      } else if (result && result.reason === "ethers") {
        detail =
          "ethers.js did not load, so the anchor could not be read. Signature checks above still stand.";
      } else if (result && result.reason === "hash") {
        detail = "This presentation has no readable 32-byte record hash to look up.";
      } else if (result && result.detail) {
        detail = `The Sepolia RPC could not be reached (${result.detail}); no claim is made about the anchor.`;
      }
      return {
        ...base,
        state: "unavailable",
        tone: "amber",
        title: "Anchor check unavailable",
        detail,
      };
    }

    if (result.exists && result.revoked) {
      return {
        ...base,
        state: "revoked",
        tone: "red",
        title: "Revoked on-chain",
        detail: `The issuer revoked this record on Sepolia at ${formatTime(result.timestamp)}.`,
        issuer: result.issuer,
        issuerUrl: explorerLink(config.explorer, "address", result.issuer),
        timestamp: result.timestamp,
        txHash,
        txUrl: explorerLink(config.explorer, "tx", txHash),
        blockUrl: null,
      };
    }

    if (!result.exists) {
      return {
        ...base,
        state: "not_anchored",
        tone: "amber",
        title: opts.signaturesValid === false ? "Not anchored on-chain" : "Signed but not anchored",
        detail:
          "The registry has no anchor for this record's hash. Ask the issuer to anchor it; until then there is no public timestamp or on-chain revocation status.",
      };
    }

    return {
      ...base,
      state: "anchored",
      tone: "green",
      title: "Anchored on-chain",
      detail: `Anchored on Sepolia at ${formatTime(result.timestamp)} by issuer ${result.issuer}.`,
      issuer: result.issuer,
      issuerUrl: explorerLink(config.explorer, "address", result.issuer),
      timestamp: result.timestamp,
      txHash,
      txUrl: explorerLink(config.explorer, "tx", txHash),
    };
  }

  function combineVerdict(options) {
    const opts = options || {};
    const chainRow = opts.chainRow || null;
    if (chainRow && chainRow.state === "revoked") {
      return {
        tone: "red",
        eyebrow: "Revoked on-chain",
        title: "This record has been revoked on-chain.",
        detail: `${chainRow.detail} Treat every copy as revoked.`,
      };
    }
    if (!opts.signaturesValid) {
      return {
        tone: "red",
        eyebrow: "Verification failed",
        title: "Do not trust this presentation as shown.",
        detail: opts.failureDetail || "At least one check failed.",
      };
    }
    if (chainRow && chainRow.state === "anchored") {
      return {
        tone: "green",
        eyebrow: "Verified",
        title: "This record is intact, presented by its holder and anchored on Sepolia.",
        detail:
          "Signature checks passed in your browser and the registry confirms the record's hash is anchored and not revoked.",
      };
    }
    if (chainRow && chainRow.state === "not_anchored") {
      return {
        tone: "amber",
        eyebrow: "Not anchored",
        title: "Signatures check out, but this record is not anchored on-chain.",
        detail:
          "The registry has no anchor for this record's hash. Ask the issuer to anchor it; there is no public timestamp or on-chain revocation status yet.",
      };
    }
    return {
      tone: "amber",
      eyebrow: "Anchor check unavailable",
      title: "Signatures check out, but the on-chain anchor could not be checked.",
      detail:
        "The signature checks above are complete. The chain could not be read, so this page does not claim the record is anchored.",
    };
  }

  root.SentinelChain = {
    REGISTRY_ABI,
    TESTNET_NOTE,
    buildChainRow,
    combineVerdict,
    explorerLink,
    formatTime,
    normalizeConfig,
    normalizeHash,
    readAnchor,
  };
})(typeof globalThis !== "undefined" ? globalThis : window);
