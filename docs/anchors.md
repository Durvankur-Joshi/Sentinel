# Live Sepolia anchors (A1)

All transactions below are on **Sepolia testnet** (chain id `11155111`), using a
throwaway deployer/issuer wallet. Only the 32-byte `record_hash` of each record
is written on-chain; names, colleges, skills, salts, logs and summaries never
leave the server. Sepolia is a testnet demo of the mechanism, not
production-grade trust.

## Deployment

| Item | Value |
|---|---|
| Registry contract | [`0xEF970FC04f5F47aF571766f5D1f8D97F6EABD7C2`](https://sepolia.etherscan.io/address/0xEF970FC04f5F47aF571766f5D1f8D97F6EABD7C2) |
| Deploy transaction | [`0x8a2be8249a650c85a5aed7aacdb92047b17612d4976de9835d72e3527d9561bf`](https://sepolia.etherscan.io/tx/0x8a2be8249a650c85a5aed7aacdb92047b17612d4976de9835d72e3527d9561bf) (block `12435906`) |
| Deployer / issuer wallet (`isIssuer = true`) | [`0x2008979126827c838417D34862BBD6E1F321021f`](https://sepolia.etherscan.io/address/0x2008979126827c838417D34862BBD6E1F321021f) |
| Explorer | <https://sepolia.etherscan.io> |

The address is configured in the local `.env` as `REGISTRY_ADDRESS` (never
committed). The RPC URL and deployer private key also live only in `.env`.

## Anchored records and presentations

| Role | Record id | Presentation | On-chain state | Anchor tx | Revoke tx |
|---|---|---|---|---|---|
| Demo record (pre-anchored, kept valid) | `r_73e3d53bbcb8` | `/v/p_d2da68faf141` | Anchored, not revoked | [`0x2f921f02…03786`](https://sepolia.etherscan.io/tx/0x2f921f02358a616711f0f36d9622bece214bc09693bc2244aef6a17f75103786) (block `12435922`) | — |
| Revoked on-chain | `r_2eeede830478` | `/v/p_58dee85941d2` | Anchored, then revoked on-chain | [`0xccbadff7…5e45db5`](https://sepolia.etherscan.io/tx/0xccbadff77fa7ee5ffc472548dbd62eab903215c1103e7d629bf2d30bc5e45db5) (block `12435923`) | [`0x07149c91…589a0b`](https://sepolia.etherscan.io/tx/0x07149c911560e15bd2adf75dd148b445a74f6d3aac43510403d601f7b8589a0b) (block `12435924`) |
| Spare anchored record | `r_2323483a3e1e` | `/v/p_0b243d1c2060` | Anchored, not revoked | [`0x958a3d5a…9e9e594`](https://sepolia.etherscan.io/tx/0x958a3d5a05262eea042e0a662e93d1387d28c5ca1e41f99ed9cac60acee9e594) (block `12435925`) | — |
| Signed, not anchored (amber demo) | `r_e621eadc3907` | `/v/p_1f4fa90cba79` | Not anchored | — | — |

Full transaction hashes:

- Demo anchor: `0x2f921f02358a616711f0f36d9622bece214bc09693bc2244aef6a17f75103786`
- `r_2eeede830478` anchor: `0xccbadff77fa7ee5ffc472548dbd62eab903215c1103e7d629bf2d30bc5e45db5`
- `r_2eeede830478` revoke: `0x07149c911560e15bd2adf75dd148b445a74f6d3aac43510403d601f7b8589a0b`
- Spare anchor: `0x958a3d5a05262eea042e0a662e93d1387d28c5ca1e41f99ed9cac60acee9e594`

Record hashes (all 32 bytes):

| Record id | `record_hash` |
|---|---|
| `r_73e3d53bbcb8` | `4b14cf104a53879292e37851efb267d179890be94b7cf522a8372ecd5130e231` |
| `r_2eeede830478` | `4d982d5e20237646e14978dea0392b4ffd2b3cf30215881de10db1b3d3f76dc7` |
| `r_2323483a3e1e` | `b4738a0aa8ed2982c7736c088081e198020092e3241b5392cd0e0b41d3f0d2cc` |
| `r_e621eadc3907` | `1a859132dc4bc9d4efaae9a7a612047201f89537843f17022804c3ac6e213608` |

Each anchor was stored by `POST /api/records/{id}/anchor` after the server
re-read the transaction receipt and matched the `Anchored` event for the exact
hash. The revocation was stored with `revoke_tx` set to the on-chain
transaction.

## Verifier states

With the local server running and `.env` configured:

- `http://localhost:8000/v/p_d2da68faf141` — green verdict + green on-chain row
  ("Anchored on-chain").
- `http://localhost:8000/v/p_58dee85941d2` — red verdict + red "Revoked on-chain"
  row (on-chain revocation overrides everything).
- `http://localhost:8000/v/p_0b243d1c2060` — spare green on-chain row.
- `http://localhost:8000/v/p_1f4fa90cba79` — amber "Signed but not anchored"
  row (signatures pass, no on-chain anchor).

The demo record `r_73e3d53bbcb8` is already anchored in the local
`data/sentinel.db`, so the live demo never needs MetaMask or gas for the happy
path. A fresh clone still gets an unanchored demo record from `seed_demo`;
anchoring it needs the configured throwaway issuer wallet and Sepolia ETH.
