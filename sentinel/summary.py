"""Summary Agent: fact sheet -> paraphrase + translation, fixed limitations (spec 6.5).

Code computes the facts first: per skill, completed event count, success
rate in basis points, maximum difficulty, active hours and the tuned level
(Advanced >= 12 events, success >= 80%, max difficulty >= 4; Intermediate
>= 6 events and max difficulty >= 3; else Beginner). Gemini only paraphrases
those facts into 2-3 English sentences and then translates them to Hindi and
Marathi. Every number in generated text must exist in the fact sheet
(regex); otherwise a deterministic template sentence is used. The
limitations paragraph is fixed text in every language and is never generated.

The signed record stores one Hindi/Marathi field (`summary_hi|mr`, spec 7.2)
holding both translations so `/api/summary/{id}?lang=hi|mr` can serve either
without issuing a different record. The signed `limitations` field is the
fixed English text; the localized fixed texts live next to it in this module
and are what the summary endpoint and UI return.

[ASSUMPTION] `active_hours` is the tagged completed work duration rounded to
the nearest hour, half up, using integer arithmetic only. The Hindi and
Marathi fixed texts and templates need a native-speaker check (spec 16).
"""

from __future__ import annotations

import json
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from sentinel.config import Settings
from sentinel.schemas import clean_schema_for_gemini

Language = Literal["en", "hi", "mr"]
LANGUAGES: tuple[Language, ...] = ("en", "hi", "mr")
SUMMARY_MAX_CHARS = 2000
ADVANCED_MIN_EVENTS = 12
ADVANCED_MIN_SUCCESS_BP = 8000
ADVANCED_MIN_DIFFICULTY = 4
INTERMEDIATE_MIN_EVENTS = 6
INTERMEDIATE_MIN_DIFFICULTY = 3

LIMITATIONS_EN = (
    "This record shows that the listed work sessions existed in the platform's logs, "
    "passed automated and, where noted, human checks, and have not been changed since "
    "issue. It does not prove who did the work or that the person has the skill."
)
LIMITATIONS_HI = (
    "यह रिकॉर्ड दर्शाता है कि सूचीबद्ध कार्य सत्र प्लेटफ़ॉर्म के लॉग में मौजूद थे, "
    "स्वचालित और, जहाँ उल्लेख किया गया हो, मानव जाँचों में उत्तीर्ण हुए, और जारी होने "
    "के बाद से बदले नहीं गए हैं। यह इस बात का प्रमाण नहीं है कि काम किसने किया या "
    "उस व्यक्ति में वह कौशल है।"
)
LIMITATIONS_MR = (
    "हा रेकॉर्ड दर्शवितो की सूचीबद्ध कार्य सत्र प्लॅटफॉर्मच्या लॉगमध्ये होते, स्वयंचलित "
    "आणि जिथे नमूद केले आहे तिथे मानवी तपासणीत उत्तीर्ण झाले, आणि जारी झाल्यापासून "
    "बदललेले नाहीत. हे काम कोणी केले किंवा त्या व्यक्तीकडे ते कौशल्य आहे हे सिद्ध करत नाही."
)
LIMITATIONS_BY_LANG: dict[str, str] = {
    "en": LIMITATIONS_EN,
    "hi": LIMITATIONS_HI,
    "mr": LIMITATIONS_MR,
}
LIMITATIONS_TEXT = LIMITATIONS_EN
SUMMARY_EN_FIELD = "summary_en"
SUMMARY_HI_MR_FIELD = "summary_hi|mr"
SUMMARY_FIELDS: tuple[str, ...] = (SUMMARY_EN_FIELD, SUMMARY_HI_MR_FIELD)

_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_NUMBER_RE = re.compile(r"\d+")
_SENTENCE_SPLIT_RE = re.compile(r"[.!?]+")

SUMMARY_SYSTEM_PROMPT = (
    "You write short, plain-language skill record summaries for Sentinel. "
    "Use only the facts in the supplied JSON fact sheet. Never invent numbers, "
    "skills, employers, names or claims. Write 2 or 3 English sentences and "
    "do not write a limitations paragraph. Return only JSON matching the "
    'schema {"text": "..."}.'
)
TRANSLATE_SYSTEM_PROMPT = (
    "You translate a short skill record summary. Translate faithfully into the requested "
    "language. Keep every number exactly unchanged and add no new facts or numbers. "
    "Do not add a limitations paragraph. Return only JSON matching the schema "
    '{"text": "..."}.'
)

LEVEL_HI = {
    "Beginner": "प्रारंभिक",
    "Intermediate": "मध्यम",
    "Advanced": "उन्नत",
}
LEVEL_MR = {
    "Beginner": "प्रारंभिक",
    "Intermediate": "मध्यम",
    "Advanced": "प्रगत",
}


class SkillFact(BaseModel):
    """Facts for one skill, computed by code before any text generation."""

    model_config = ConfigDict(extra="forbid")

    tag: str
    events: int = Field(ge=0)
    success_bp: int = Field(ge=0, le=10000)
    success_pct: int = Field(ge=0, le=100)
    max_difficulty: int = Field(ge=0, le=5)
    active_hours: int = Field(ge=0)
    level: Literal["Beginner", "Intermediate", "Advanced"]


class SummaryFacts(BaseModel):
    """The complete fact sheet handed to the Summary Agent."""

    model_config = ConfigDict(extra="forbid")

    skills: list[SkillFact]


class SummaryText(BaseModel):
    """Structured output schema for one paraphrase or translation."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=SUMMARY_MAX_CHARS)


class SummaryBundle(BaseModel):
    """Generated summaries for all languages plus the fixed limitations texts."""

    model_config = ConfigDict(extra="forbid")

    summary_en: str
    summary_hi: str
    summary_mr: str
    limitations: dict[str, str]


def level_for(
    events: int, success_bp: int, max_difficulty: int
) -> Literal["Beginner", "Intermediate", "Advanced"]:
    """Tuned level rules from spec 6.5."""
    if (
        events >= ADVANCED_MIN_EVENTS
        and success_bp >= ADVANCED_MIN_SUCCESS_BP
        and max_difficulty >= ADVANCED_MIN_DIFFICULTY
    ):
        return "Advanced"
    if events >= INTERMEDIATE_MIN_EVENTS and max_difficulty >= INTERMEDIATE_MIN_DIFFICULTY:
        return "Intermediate"
    return "Beginner"


def build_fact_sheet(sessions: list[dict[str, Any]]) -> SummaryFacts:
    """Compute per-skill facts from the stored validation sessions payload."""
    completed = [
        event
        for session in sessions
        for event in session.get("events", [])
        if event.get("completed")
    ]
    tags = sorted(
        {
            tag
            for event in completed
            for tag in event.get("skill_tags", [])
            if isinstance(tag, str) and tag
        }
    )
    skill_facts: list[SkillFact] = []
    for tag in tags:
        tagged = [event for event in completed if tag in event.get("skill_tags", [])]
        events = len(tagged)
        wins = sum(1 for event in tagged if event.get("success") is True)
        success_bp = (wins * 10000) // events if events else 0
        max_difficulty = max((int(event.get("difficulty", 0)) for event in tagged), default=0)
        active_seconds = sum(int(event.get("duration_s", 0)) for event in tagged)
        active_hours = (active_seconds + 1800) // 3600
        skill_facts.append(
            SkillFact(
                tag=tag,
                events=events,
                success_bp=success_bp,
                success_pct=success_bp // 100,
                max_difficulty=max_difficulty,
                active_hours=active_hours,
                level=level_for(events, success_bp, max_difficulty),
            )
        )
    return SummaryFacts(skills=skill_facts)


def fact_sheet_numbers(facts: SummaryFacts) -> set[str]:
    """Every integer that appears in the fact sheet, as decimal strings.

    Deliberately excludes the number of skills: it is list length, not a
    field value in the JSON fact sheet, so text mentioning it is rejected.
    """
    allowed: set[str] = set()
    for skill in facts.skills:
        allowed.update(
            {
                str(skill.events),
                str(skill.success_bp),
                str(skill.success_pct),
                str(skill.max_difficulty),
                str(skill.active_hours),
            }
        )
    return allowed


def numbers_in_text(text: str) -> set[str]:
    """Numbers found in output text, normalizing Devanagari digits to ASCII."""
    return set(_NUMBER_RE.findall(text.translate(_DEVANAGARI_DIGITS)))


def numbers_allowed(text: str, facts: SummaryFacts) -> bool:
    """True when every number in `text` exists somewhere in the fact sheet."""
    return numbers_in_text(text) <= fact_sheet_numbers(facts)


def summary_numbers_ok(text: str, facts: SummaryFacts) -> bool:
    """Spec 6.5 number check (every number must exist in the fact sheet)."""
    return numbers_allowed(text, facts)


def fixed_template_sentence(facts: SummaryFacts, lang: Language) -> str:
    """Deterministic 2-sentence template used when generated text fails checks."""
    if not facts.skills:
        if lang == "hi":
            return (
                "सहमति वाले सत्रों में कौशल से जुड़े कोई पूर्ण कार्य नहीं मिले। "
                "इसलिए रिपोर्ट करने के लिए कोई कौशल स्तर नहीं है।"
            )
        if lang == "mr":
            return (
                "संमती दिलेल्या सत्रांमध्ये कौशल्याशी संबंधित पूर्ण झालेली कार्ये आढळली नाहीत. "
                "त्यामुळे नोंदवण्यासाठी कोणतेही कौशल्य स्तर नाही."
            )
        return (
            "No completed skill events were found in the consented sessions. "
            "There is therefore no skill level to report."
        )
    phrases: list[str] = []
    for skill in facts.skills:
        if lang == "hi":
            level = LEVEL_HI[skill.level]
            phrases.append(
                f"{skill.tag}: {skill.events} पूर्ण कार्य, {skill.success_pct}% सफलता, "
                f"अधिकतम कठिनाई {skill.max_difficulty}, {skill.active_hours} सक्रिय घंटे "
                f"({level})"
            )
        elif lang == "mr":
            level = LEVEL_MR[skill.level]
            phrases.append(
                f"{skill.tag}: {skill.events} पूर्ण झालेली कार्ये, {skill.success_pct}% यश, "
                f"कमाल कठिनाई {skill.max_difficulty}, {skill.active_hours} सक्रिय तास "
                f"({level})"
            )
        else:
            phrases.append(
                f"{skill.tag}: {skill.events} completed events, {skill.success_pct}% success, "
                f"maximum difficulty {skill.max_difficulty}, {skill.active_hours} active "
                f"hours ({skill.level})"
            )
    joined = "; ".join(phrases)
    if lang == "hi":
        return (
            f"तथ्य पत्रक में यही आँकड़े दर्ज हैं: {joined}। "
            "ये आँकड़े केवल सहमति वाले सत्रों से लिए गए हैं और इन्हें बदला नहीं गया है।"
        )
    if lang == "mr":
        return (
            f"तथ्य पत्रकात ही आकडेवारी नोंदलेली आहे: {joined}. "
            "ही आकडेवारी केवळ संमती दिलेल्या सत्रांमधून घेतली आहे आणि बदललेली नाही."
        )
    return (
        f"The fact sheet records exactly these numbers: {joined}. "
        "These facts come only from the consented sessions and the numbers are unchanged."
    )


def _sentence_count(text: str) -> int:
    return len([part for part in _SENTENCE_SPLIT_RE.split(text.strip()) if part.strip()])


def _compact_facts_json(facts: SummaryFacts) -> str:
    return json.dumps(
        facts.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


def _generate_text(
    client: Any,
    *,
    settings: Settings,
    system: str,
    user: str,
) -> str | None:
    """One structured Gemini call with the configured model fallback."""
    from google.genai import types

    models: list[str] = [settings.sentinel_model]
    if settings.sentinel_model_fallback and settings.sentinel_model_fallback not in models:
        models.append(settings.sentinel_model_fallback)
    for model in models:
        config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=0,
            response_mime_type="application/json",
            response_schema=clean_schema_for_gemini(SummaryText),
        )
        try:
            response = client.models.generate_content(
                model=model, contents=user, config=config
            )
        except Exception:
            continue
        try:
            parsed = getattr(response, "parsed", None)
            if isinstance(parsed, SummaryText):
                return parsed.text
            if isinstance(parsed, dict):
                return SummaryText.model_validate(parsed).text
            text = getattr(response, "text", None)
            if isinstance(text, str):
                return SummaryText.model_validate_json(text).text
        except Exception:
            continue
    return None


def _valid_english(text: str, facts: SummaryFacts) -> bool:
    cleaned = text.strip()
    return (
        bool(cleaned)
        and _sentence_count(cleaned) in (2, 3)
        and summary_numbers_ok(cleaned, facts)
    )


def generate_summaries(
    facts: SummaryFacts,
    settings: Settings,
    *,
    client: Any | None = None,
) -> SummaryBundle:
    """Paraphrase facts in English, translate to Hindi and Marathi, add limitations.

    Missing API key or any model/validation failure falls back to the fixed
    template for that language; limitations are always the fixed texts.
    """
    fallback = {lang: fixed_template_sentence(facts, lang) for lang in LANGUAGES}
    active_client = client
    if active_client is None:
        if not settings.gemini_api_key:
            return _bundle(fallback)
        from google import genai

        try:
            active_client = genai.Client(api_key=settings.gemini_api_key)
        except Exception:
            return _bundle(fallback)

    facts_json = _compact_facts_json(facts)
    en_prompt = (
        "Paraphrase this fact sheet into 2 or 3 short English sentences. Use only facts "
        "and numbers that appear in the fact sheet, and do not write limitations. "
        'Return only JSON {"text": "..."}.\n'
        f"Fact sheet JSON: {facts_json}"
    )
    generated = dict(fallback)
    english = _generate_text(
        active_client,
        settings=settings,
        system=SUMMARY_SYSTEM_PROMPT,
        user=en_prompt,
    )
    if english is not None and _valid_english(english, facts):
        generated["en"] = english.strip()
    source = generated["en"]

    for lang, instruction in (
        ("hi", "Hindi (Devanagari script)"),
        ("mr", "Marathi (Devanagari script)"),
    ):
        translate_prompt = (
            f"Translate the following English summary into {instruction}. Keep the same "
            "facts and numbers; do not add a limitations paragraph. "
            'Return only JSON {"text": "..."}.\n'
            f"English summary: {source}"
        )
        translated = _generate_text(
            active_client,
            settings=settings,
            system=TRANSLATE_SYSTEM_PROMPT,
            user=translate_prompt,
        )
        if (
            translated is not None
            and translated.strip()
            and summary_numbers_ok(translated.strip(), facts)
        ):
            generated[lang] = translated.strip()
    return _bundle(generated)


def _bundle(summaries: dict[str, str]) -> SummaryBundle:
    return SummaryBundle(
        summary_en=summaries["en"],
        summary_hi=summaries["hi"],
        summary_mr=summaries["mr"],
        limitations=dict(LIMITATIONS_BY_LANG),
    )


def summary_disclosure_values(bundle: SummaryBundle) -> dict[str, Any]:
    """Map a bundle to the signed hideable field values of spec 7.2."""
    return {
        SUMMARY_EN_FIELD: bundle.summary_en,
        SUMMARY_HI_MR_FIELD: {"hi": bundle.summary_hi, "mr": bundle.summary_mr},
        "limitations": LIMITATIONS_EN,
    }


def summary_for_language(
    fields: dict[str, list[Any]], lang: Language
) -> tuple[str | None, str, list[str]]:
    """Read `(summary, limitations, available_languages)` from stored disclosures.

    Returns `(None, limitations, available)` when no summary was stored for
    that language (for example a pre-D5 record); the API maps that to a
    stable error. Limitations are always the fixed text for the language.
    """
    summary: str | None = None
    available: set[str] = set()
    en_disclosure = fields.get(SUMMARY_EN_FIELD)
    if (
        isinstance(en_disclosure, list)
        and len(en_disclosure) == 3
        and isinstance(en_disclosure[2], str)
    ):
        available.add("en")
        if lang == "en":
            summary = en_disclosure[2]
    hi_mr_disclosure = fields.get(SUMMARY_HI_MR_FIELD)
    if (
        isinstance(hi_mr_disclosure, list)
        and len(hi_mr_disclosure) == 3
        and isinstance(hi_mr_disclosure[2], dict)
    ):
        values = hi_mr_disclosure[2]
        if isinstance(values.get("hi"), str):
            available.add("hi")
            if lang == "hi":
                summary = values["hi"]
        if isinstance(values.get("mr"), str):
            available.add("mr")
            if lang == "mr":
                summary = values["mr"]
    order = {code: index for index, code in enumerate(LANGUAGES)}
    return summary, LIMITATIONS_BY_LANG[lang], sorted(available, key=order.__getitem__)


__all__ = [
    "ADVANCED_MIN_DIFFICULTY",
    "ADVANCED_MIN_EVENTS",
    "ADVANCED_MIN_SUCCESS_BP",
    "INTERMEDIATE_MIN_DIFFICULTY",
    "INTERMEDIATE_MIN_EVENTS",
    "LANGUAGES",
    "LIMITATIONS_BY_LANG",
    "LIMITATIONS_EN",
    "LIMITATIONS_HI",
    "LIMITATIONS_MR",
    "LIMITATIONS_TEXT",
    "SUMMARY_EN_FIELD",
    "SUMMARY_FIELDS",
    "SUMMARY_HI_MR_FIELD",
    "Language",
    "SkillFact",
    "SummaryBundle",
    "SummaryFacts",
    "SummaryText",
    "build_fact_sheet",
    "fact_sheet_numbers",
    "fixed_template_sentence",
    "generate_summaries",
    "level_for",
    "numbers_allowed",
    "numbers_in_text",
    "summary_disclosure_values",
    "summary_for_language",
    "summary_numbers_ok",
]
