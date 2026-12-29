"""Tests for the shared skill vocabulary (improvement spec 3.4)."""

from __future__ import annotations

from sentinel.skills_vocab import CANONICAL_SKILLS, GENERATOR_SKILLS, is_canonical, normalise


def test_canonical_list_is_unique_and_lowercase() -> None:
    assert len(CANONICAL_SKILLS) == len(set(CANONICAL_SKILLS))
    assert all(tag == tag.lower() and " " not in tag for tag in CANONICAL_SKILLS)
    assert CANONICAL_SKILLS[: len(GENERATOR_SKILLS)] == GENERATOR_SKILLS


def test_normalise_aliases_and_case_whitespace() -> None:
    assert normalise("Python") == "python"
    assert normalise("  py ") == "python"
    assert normalise("Python3") == "python"
    assert normalise("Machine  Learning") == "machine-learning"
    assert normalise("machine_learning") == "machine-learning"
    assert normalise("node.js") == "javascript"
    assert normalise("JS") == "javascript"
    assert normalise("PostgreSQL") == "sql"
    assert normalise("Data Visualisation") == "visualization"
    assert normalise("C++") == "cpp"
    assert normalise("AWS") == "cloud"


def test_normalise_canonical_tags_are_idempotent() -> None:
    for tag in CANONICAL_SKILLS:
        assert normalise(tag) == tag
        assert is_canonical(tag)


def test_unknown_or_empty_names_normalise_to_none() -> None:
    assert normalise("quantum basket weaving") is None
    assert normalise("") is None
    assert normalise("   ") is None
    assert normalise("underwater pottery") is None


def test_generator_uses_canonical_vocabulary() -> None:
    from sentinel.generator.personas import EXPERT_SKILLS, FAKER_SKILLS, SKILLS

    assert SKILLS is GENERATOR_SKILLS
    for tag in (*SKILLS, *EXPERT_SKILLS, *FAKER_SKILLS):
        assert is_canonical(tag), tag
