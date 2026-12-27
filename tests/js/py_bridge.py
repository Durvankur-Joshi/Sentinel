"""Bridge used by the Node cross-check to exercise Python crypto from JS.

Usage: python tests/js/py_bridge.py sign|verify < request.json
  sign   -> {"payload", "message_hex", "jwk", "kid", "signature"}
  verify -> {"ok": bool}
Run from the repository root with the package installed (`pip install -e ".[dev]"`).
"""

from __future__ import annotations

import json
import sys
from typing import Any

from sentinel.canon import canon
from sentinel.crypto import (
    kid_of,
    public_jwk,
    public_key_from_jwk,
    sign_es256,
    verify_es256,
)
from sentinel.keys import generate_private_key


def _sign(request: dict[str, Any]) -> dict[str, Any]:
    payload = request["payload"]
    message = canon(payload)
    private_key = generate_private_key()
    public_key = private_key.public_key()
    return {
        "payload": payload,
        "message_hex": message.hex(),
        "jwk": public_jwk(public_key),
        "kid": kid_of(public_key),
        "signature": sign_es256(private_key, message),
    }


def _verify(request: dict[str, Any]) -> dict[str, Any]:
    if "message_hex" in request:
        message = bytes.fromhex(request["message_hex"])
    else:
        message = canon(request["payload"])
    public_key = public_key_from_jwk(request["jwk"])
    return {"ok": verify_es256(public_key, message, request["signature"])}


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[1] not in ("sign", "verify"):
        print("usage: py_bridge.py sign|verify", file=sys.stderr)
        return 2
    request = json.loads(sys.stdin.read())
    response = _sign(request) if argv[1] == "sign" else _verify(request)
    json.dump(response, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
