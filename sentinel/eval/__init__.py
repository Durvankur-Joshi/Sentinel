"""D6 evaluation package: metrics, baselines, tamper harness and frozen runs.

The evaluation works only on synthetic generator batches. It reports honest
numbers, including false positives on genuine hard cases and misses on the
careful faker; no live network is needed for the deterministic systems.
"""
