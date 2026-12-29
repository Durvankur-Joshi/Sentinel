"""Check that the committed D6 test-split artifact is present and well-formed."""

from __future__ import annotations

import json
import re
from pathlib import Path

from sentinel.eval.metrics import ALL_PERSONAS
from sentinel.eval.run_eval import SYSTEM_NAMES

RESULTS = Path(__file__).resolve().parents[1] / "sentinel" / "eval" / "results" / "test.json"


def test_committed_test_results_document() -> None:
    assert RESULTS.is_file(), "commit the frozen D6 test results JSON"
    document = json.loads(RESULTS.read_text(encoding="utf-8"))
    assert document["schema_version"] == "sentinel-eval/1"
    assert document["split"] == "test"
    assert document["seeds"] == {"first": 1000, "last": 1299, "per_persona": 300}
    assert document["personas"] == list(ALL_PERSONAS)
    assert document["rules_version"]
    assert re.fullmatch(r"[0-9a-f]{40}", document["git_commit"])
    assert document["generated_at"]

    systems = document["systems"]
    assert set(systems) == set(SYSTEM_NAMES)
    for name in ("b1_count_only", "b2_signature_only", "a1_rules_only"):
        system = systems[name]
        assert system["status"] == "completed"
        overall = system["overall"]
        assert overall["n"] == 300 * len(ALL_PERSONAS)
        assert set(system["by_persona"]) == set(ALL_PERSONAS)
        counts = overall["status_counts"]
        assert sum(counts.values()) == overall["n"]
        assert 0 <= overall["validation_accuracy_bp"] <= 10000
    # Live LLM ablations were not run for this frozen artifact (documented in README).
    for name in ("a2_rules_llm_no_humans", "full_rules_llm_human"):
        assert systems[name]["status"] == "not_run"
        assert "llm" in systems[name]["reason"].lower()

    tamper = document["tamper"]
    assert tamper["records"] == 200
    assert tamper["baseline_valid"] == 200
    assert tamper["rejected"] == 200
    assert tamper["rejection_rate_bp"] == 10000
    assert tamper["target_met"] is True
    assert len(tamper["categories"]) == 6
    assert all(item["tried"] == item["rejected"] for item in tamper["categories"].values())

    fields = document["fields_disclosed"]
    assert fields["measured"] is True
    assert fields["average_revealed_fields"] == 4.0

    trials = document["verification_time"]
    assert trials["target_seconds"] == 60
    if trials["measured"]:
        assert trials["participants"] >= 5
        assert trials["median_seconds"] is not None
        assert trials["slowest_seconds"] is not None
    else:
        assert trials["participants"] == 0
        assert trials["reason"]
