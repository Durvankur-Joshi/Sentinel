"""Summary Agent tests (spec 6.5): fact sheet, levels, numbers, templates, languages."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.orm import Session

from sentinel.config import Settings
from sentinel.generator.mock_signer import MockRingsSigner
from sentinel.schemas import clean_schema_for_gemini
from sentinel.summary import (
    LIMITATIONS_BY_LANG,
    LIMITATIONS_EN,
    LIMITATIONS_HI,
    LIMITATIONS_MR,
    SUMMARY_EN_FIELD,
    SUMMARY_FIELDS,
    SUMMARY_HI_MR_FIELD,
    SkillFact,
    SummaryFacts,
    SummaryText,
    build_fact_sheet,
    fact_sheet_numbers,
    fixed_template_sentence,
    generate_summaries,
    level_for,
    numbers_in_text,
    summary_disclosure_values,
    summary_for_language,
    summary_numbers_ok,
)
from tests.fakes import FakeClient, TextResponse
from tests.helpers import validation_for_persona

T0 = datetime(2026, 12, 26, 10, 0, 0, tzinfo=UTC)
NOW = datetime(2026, 12, 27, 12, 0, 0, tzinfo=UTC)


def _settings(**overrides) -> Settings:
    values = {"_env_file": None, "gemini_api_key": ""}
    values.update(overrides)
    return Settings(**values)


def _facts() -> SummaryFacts:
    return SummaryFacts(
        skills=[
            SkillFact(
                tag="python",
                events=13,
                success_bp=8461,
                success_pct=84,
                max_difficulty=4,
                active_hours=12,
                level="Advanced",
            ),
            SkillFact(
                tag="sql",
                events=6,
                success_bp=5000,
                success_pct=50,
                max_difficulty=3,
                active_hours=4,
                level="Intermediate",
            ),
        ]
    )


def _text(text: str) -> TextResponse:
    return TextResponse(parsed=SummaryText(text=text), text=f'{{"text":"{text}"}}')


def test_level_rules_follow_spec_thresholds() -> None:
    assert level_for(12, 8000, 4) == "Advanced"
    assert level_for(11, 8000, 4) == "Intermediate"
    assert level_for(12, 7999, 4) == "Intermediate"
    assert level_for(12, 8000, 3) == "Intermediate"
    assert level_for(6, 0, 3) == "Intermediate"
    assert level_for(5, 10000, 5) == "Beginner"
    assert level_for(6, 10000, 2) == "Beginner"


def test_fact_sheet_is_computed_by_code_from_completed_events(
    session: Session, signer: MockRingsSigner
) -> None:
    validation = validation_for_persona(
        session, signer, "genuine", 7, consent_now=T0, now=NOW
    )
    facts = build_fact_sheet(validation.result["sessions"])
    by_tag = {skill.tag: skill for skill in facts.skills}
    assert set(by_tag) == {
        "data-cleaning",
        "pandas",
        "python",
        "sql",
        "statistics",
        "visualization",
        "web-scraping",
    }
    assert by_tag["sql"].events == 8
    assert by_tag["sql"].success_bp == 10000
    assert by_tag["sql"].success_pct == 100
    assert by_tag["sql"].max_difficulty == 5
    assert by_tag["sql"].level == "Intermediate"
    assert by_tag["data-cleaning"].success_bp == 6666
    assert by_tag["data-cleaning"].success_pct == 66  # integer only, no floats
    assert all(isinstance(skill.active_hours, int) for skill in facts.skills)

    # Events that are not completed do not enter the fact sheet.
    empty = build_fact_sheet(
        [
            {
                "events": [
                    {
                        "completed": False,
                        "success": True,
                        "skill_tags": ["python"],
                        "difficulty": 5,
                        "duration_s": 3600,
                    }
                ]
            }
        ]
    )
    assert empty.skills == []
    assert empty.model_dump(mode="json") == {"skills": []}


def test_number_check_accepts_fact_sheet_numbers_and_devanagari_digits() -> None:
    facts = _facts()
    allowed = fact_sheet_numbers(facts)
    assert allowed == {"13", "8461", "84", "4", "12", "6", "5000", "50", "3"}
    # The number of skills (2) is not a fact-sheet field, so it is rejected.
    assert "2" not in allowed
    assert numbers_in_text("१३ completed events and ८४% success") == {"13", "84"}
    assert numbers_in_text("६ पूर्ण कार्ये") == {"6"}
    assert summary_numbers_ok("Python had 13 completed events with 84% success.", facts)
    assert summary_numbers_ok("पायथन में १३ पूर्ण कार्य और ८४% सफलता रही।", facts)
    assert not summary_numbers_ok("Python had 99 completed events.", facts)
    assert not summary_numbers_ok("2 skills are listed with 13 events.", facts)


def test_fixed_template_is_two_sentences_and_fixed_limitations_are_constants() -> None:
    facts = _facts()
    for lang in ("en", "hi", "mr"):
        template = fixed_template_sentence(facts, lang)
        assert isinstance(template, str) and template
        assert summary_numbers_ok(template, facts)
        assert LIMITATIONS_BY_LANG[lang] == {
            "en": LIMITATIONS_EN,
            "hi": LIMITATIONS_HI,
            "mr": LIMITATIONS_MR,
        }[lang]
        assert "does not prove" in LIMITATIONS_EN
    english = fixed_template_sentence(facts, "en")
    assert english.count(". ") == 1 and english.endswith(".")
    assert fixed_template_sentence(SummaryFacts(skills=[]), "en").count(". ") == 1
    assert LIMITATIONS_HI != LIMITATIONS_EN
    assert LIMITATIONS_MR != LIMITATIONS_EN
    assert LIMITATIONS_HI != LIMITATIONS_MR
    assert "प्रमाण नहीं" in LIMITATIONS_HI
    assert "सिद्ध करत नाही" in LIMITATIONS_MR


def test_no_api_key_returns_deterministic_templates_without_calling_a_model() -> None:
    facts = _facts()
    settings = _settings()
    bundle = generate_summaries(facts, settings, client=None)
    assert bundle.summary_en == fixed_template_sentence(facts, "en")
    assert bundle.summary_hi == fixed_template_sentence(facts, "hi")
    assert bundle.summary_mr == fixed_template_sentence(facts, "mr")
    assert bundle.limitations == LIMITATIONS_BY_LANG
    values = summary_disclosure_values(bundle)
    assert values == {
        SUMMARY_EN_FIELD: bundle.summary_en,
        SUMMARY_HI_MR_FIELD: {"hi": bundle.summary_hi, "mr": bundle.summary_mr},
        "limitations": LIMITATIONS_EN,
    }
    assert SUMMARY_FIELDS == ("summary_en", "summary_hi|mr")


def test_mocked_paraphrase_and_translation_are_accepted() -> None:
    facts = _facts()
    english = (
        "Python shows 13 completed events with 84% success at difficulty up to 4. "
        "SQL shows 6 completed events with 50% success at difficulty up to 3."
    )
    hindi = "पायथन में १३ पूर्ण कार्य और ८४% सफलता है। SQL में ६ पूर्ण कार्य हैं।"
    marathi = "पायथनमध्ये १३ पूर्ण कार्ये आणि ८४% यश आहे. SQL मध्ये ६ पूर्ण कार्ये आहेत."
    client = FakeClient(responses=[_text(english), _text(hindi), _text(marathi)])
    bundle = generate_summaries(facts, _settings(), client=client)
    assert bundle.summary_en == english
    assert bundle.summary_hi == hindi
    assert bundle.summary_mr == marathi
    assert bundle.limitations == LIMITATIONS_BY_LANG
    assert len(client.models.calls) == 3
    en_call, hi_call, mr_call = client.models.calls
    en_config = en_call["config"]
    assert en_config.temperature == 0
    assert en_config.response_mime_type == "application/json"
    assert en_config.response_schema == clean_schema_for_gemini(SummaryText)
    assert "13" in en_call["contents"] and "8461" in en_call["contents"]
    assert "Hindi" in hi_call["contents"]
    assert "Marathi" in mr_call["contents"]
    assert english in hi_call["contents"]
    assert english in mr_call["contents"]


def test_generated_text_with_invented_numbers_falls_back_per_language() -> None:
    facts = _facts()
    invented_english = "Python shows 999 completed events. SQL looks great."
    valid_hindi = "पायथन में १३ पूर्ण कार्य और ८४% सफलता है। SQL में ६ पूर्ण कार्य हैं।"
    invented_marathi = "पायथनमध्ये १३ पूर्ण कार्ये आणि १२३% यश आहे. SQL मध्ये ६ कार्ये आहेत."
    client = FakeClient(
        responses=[_text(invented_english), _text(valid_hindi), _text(invented_marathi)]
    )
    bundle = generate_summaries(facts, _settings(), client=client)
    # English invented a number -> fixed English template, which is then the
    # English source passed for translation.
    assert bundle.summary_en == fixed_template_sentence(facts, "en")
    assert bundle.summary_en != invented_english
    assert bundle.summary_hi == valid_hindi
    assert bundle.summary_mr == fixed_template_sentence(facts, "mr")
    assert summary_numbers_ok(bundle.summary_en, facts)
    assert summary_numbers_ok(bundle.summary_hi, facts)
    assert summary_numbers_ok(bundle.summary_mr, facts)

    # English with the wrong number of sentences also falls back.
    too_long = "One. Two. Three. Four."
    client2 = FakeClient(
        responses=[
            _text(too_long),
            _text(fixed_template_sentence(facts, "hi")),
            _text(fixed_template_sentence(facts, "mr")),
        ]
    )
    bundle2 = generate_summaries(facts, _settings(), client=client2)
    assert bundle2.summary_en == fixed_template_sentence(facts, "en")


def test_model_failure_falls_back_to_configured_fallback_model() -> None:
    facts = _facts()
    english = (
        "Python shows 13 completed events with 84% success at difficulty up to 4. "
        "SQL shows 6 completed events with 50% success at difficulty up to 3."
    )
    hindi = "पायथन में १३ पूर्ण कार्य और ८४% सफलता है। SQL में ६ पूर्ण कार्य हैं।"
    marathi = "पायथनमध्ये १३ पूर्ण कार्ये आणि ८४% यश आहे. SQL मध्ये ६ पूर्ण कार्ये आहेत."
    settings = _settings(
        sentinel_model="primary-model", sentinel_model_fallback="backup-model"
    )

    def handler(model: str, contents, _config):
        if model == "primary-model":
            raise RuntimeError("primary unavailable")
        if "Hindi" in contents:
            return _text(hindi)
        if "Marathi" in contents:
            return _text(marathi)
        return _text(english)

    client = FakeClient(handler=handler)
    bundle = generate_summaries(facts, settings, client=client)
    assert bundle.summary_en == english
    assert bundle.summary_hi == hindi
    assert bundle.summary_mr == marathi
    # Each of the three requests tries the primary model, then the fallback.
    assert [call["model"] for call in client.models.calls] == [
        "primary-model",
        "backup-model",
        "primary-model",
        "backup-model",
        "primary-model",
        "backup-model",
    ]

    always_fail = FakeClient(handler=lambda *_args: (_ for _ in ()).throw(RuntimeError("down")))
    failed = generate_summaries(facts, settings, client=always_fail)
    assert failed.summary_en == fixed_template_sentence(facts, "en")
    assert failed.summary_hi == fixed_template_sentence(facts, "hi")
    assert failed.summary_mr == fixed_template_sentence(facts, "mr")
    assert failed.limitations == LIMITATIONS_BY_LANG


def test_summary_for_language_reads_en_and_hi_mr_disclosures() -> None:
    fields = {
        SUMMARY_EN_FIELD: ["salt", "summary_en", "English summary."],
        SUMMARY_HI_MR_FIELD: [
            "salt2",
            "summary_hi|mr",
            {"hi": "हिंदी सारांश।", "mr": "मराठी सारांश."},
        ],
        "limitations": ["salt3", "limitations", LIMITATIONS_EN],
    }
    assert summary_for_language(fields, "en") == (
        "English summary.",
        LIMITATIONS_EN,
        ["en", "hi", "mr"],
    )
    assert summary_for_language(fields, "hi") == (
        "हिंदी सारांश।",
        LIMITATIONS_HI,
        ["en", "hi", "mr"],
    )
    assert summary_for_language(fields, "mr") == (
        "मराठी सारांश.",
        LIMITATIONS_MR,
        ["en", "hi", "mr"],
    )

    # Pre-D5 or partial records: missing language returns None and lists what exists.
    only_en = {SUMMARY_EN_FIELD: ["salt", "summary_en", "English summary."]}
    assert summary_for_language(only_en, "en") == ("English summary.", LIMITATIONS_EN, ["en"])
    assert summary_for_language(only_en, "hi") == (None, LIMITATIONS_HI, ["en"])
    assert summary_for_language({}, "mr") == (None, LIMITATIONS_MR, [])
