"""CLI for the synthetic log generator.

Examples (spec sections 13 and 14):
    python -m sentinel.generator --persona genuine --seed 7 --out data/batch.json
    python -m sentinel.generator --all --seeds 0-99 --out data/dev/

Requires keys first: `python -m sentinel.keys init`.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from sentinel.config import RINGS_SIM_KEY_FILE, get_settings
from sentinel.generator.mock_signer import MockRingsSigner
from sentinel.generator.personas import PERSONAS, generate_batch


def parse_seeds(spec: str) -> list[int]:
    """Parse '0-99', '0,2,5' or '7' into a list of non-negative seeds."""
    seeds: list[int] = []
    for part in spec.split(","):
        token = part.strip()
        if not token:
            raise ValueError(f"empty seed token in {spec!r}")
        if "-" in token:
            low_text, high_text = token.split("-", 1)
            low, high = int(low_text), int(high_text)
            if low < 0 or high < low:
                raise ValueError(f"invalid seed range {token!r}")
            seeds.extend(range(low, high + 1))
        else:
            value = int(token)
            if value < 0:
                raise ValueError(f"seed must be non-negative, got {value}")
            seeds.append(value)
    if not seeds:
        raise ValueError("no seeds given")
    return seeds


def _write_batch(path: Path, batch: dict, *, indent: int | None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(batch, ensure_ascii=False, indent=indent) + "\n", encoding="utf-8"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m sentinel.generator",
        description="Generate signed synthetic Sentinel log batches (deterministic per seed).",
    )
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--persona", choices=PERSONAS, help="single persona to generate")
    target.add_argument("--all", action="store_true", help="generate every persona for --seeds")
    parser.add_argument("--seed", type=int, default=0, help="seed for --persona (default 0)")
    parser.add_argument("--seeds", default=None, help="seed list/range for --all, e.g. 0-99")
    parser.add_argument("--out", required=True, help="output file (--persona) or directory (--all)")
    parser.add_argument("--keys-dir", default=None, help="override SENTINEL_KEYS_DIR")
    args = parser.parse_args(argv)

    keys_dir = Path(args.keys_dir) if args.keys_dir else get_settings().keys_dir
    try:
        signer = MockRingsSigner.from_key_file(keys_dir / RINGS_SIM_KEY_FILE)
    except (FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.persona:
        if args.seed < 0:
            parser.error("--seed must be non-negative")
        batch = generate_batch(args.persona, args.seed, signer)
        out_path = Path(args.out)
        _write_batch(out_path, batch, indent=2)
        print(
            f"wrote {out_path} ({len(batch['events'])} events, batch_id={batch['batch_id']})"
        )
        return 0

    if not args.seeds:
        parser.error("--all requires --seeds, e.g. --seeds 0-99")
    try:
        seeds = parse_seeds(args.seeds)
    except ValueError as exc:
        parser.error(str(exc))

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    written = 0
    for persona in PERSONAS:
        for seed in seeds:
            batch = generate_batch(persona, seed, signer)
            _write_batch(out_dir / f"{persona}_{seed:04d}.json", batch, indent=None)
            written += 1
    print(f"wrote {written} batches to {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
