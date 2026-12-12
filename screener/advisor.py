import json
import logging
import re

from . import llm
from .extract import experience_years, find_skills

log = logging.getLogger(__name__)

SYSTEM = """You are a senior technical recruiter reviewing a resume against one job description.
Only use facts present in the resume and the analysis you are given. A rewrite may only reword
the original line: never add skills, tools, employers, titles or numbers that are not already
in the resume. When a stronger line needs a number the resume lacks, use a placeholder like
[X%] or [N users]. Be direct, specific and encouraging. Keep every item to one or two sentences."""

SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string"},
        "sections": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "key": {"type": "string"},
                    "strengths": {"type": "array", "items": {"type": "string"}},
                    "weaknesses": {"type": "array", "items": {"type": "string"}},
                    "rewrites": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {"before": {"type": "string"}, "after": {"type": "string"}},
                            "required": ["before", "after"],
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["key", "strengths", "weaknesses", "rewrites"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["verdict", "sections"],
    "additionalProperties": False,
}

SMALL_MODEL_SECTIONS = ("summary", "skills", "experience", "projects")


def build_prompt(cards, jd, overall, years, small=False):
    if small:  # local 3B models are slow and lose track of long prompts
        chosen = [c for c in cards if c.key in SMALL_MODEL_SECTIONS and c.present and c.score < 95]
        text_limit, jd_limit, ask = 600, 1500, "1-2 strengths, 1-3 weaknesses and up to 2 rewrites"
    else:
        chosen = cards
        text_limit, jd_limit, ask = 2500, 6000, "1-3 strengths, 1-4 weaknesses and up to 3 rewrites"

    parts = [
        f"TARGET ROLE: {jd['title'] or 'see JD'}",
        f"JD SKILLS (3=must, 2=mentioned, 1=nice): {json.dumps(jd['skills'])}",
        f"JD asks for {jd['years']}+ years" if jd["years"] else "",
        f"CANDIDATE EXPERIENCE (from dates): ~{years} years",
        f"OVERALL SCORE: {overall}/100",
    ]
    for c in chosen:
        block = (
            f"\n### SECTION key={c.key} ({c.title}) score={c.score}/100 present={c.present}\n"
            f"TEXT:\n{c.text[:text_limit] or '(missing)'}\n"
            f"RULE-BASED ISSUES: {json.dumps([i['text'] for i in c.issues[:3]])}\n"
            f"MISSING SKILLS (candidate does NOT have these): {', '.join(list(c.skill_gaps)[:8]) or 'none'}"
        )
        if not small:
            block += f"\nCOURSES WE WILL SUGGEST: {', '.join(x['title'] for x in c.courses) or 'none'}"
        parts.append(block)
    analysis = "\n".join(p for p in parts if p)

    return (
        f"<job_description>\n{jd['text'][:jd_limit]}\n</job_description>\n\n"
        f"<analysis>\n{analysis}\n</analysis>\n\n"
        f"For each section key ({', '.join(c.key for c in chosen)}) return {ask}. "
        "A rewrite's 'before' must be copied exactly from that section's TEXT and 'after' is a stronger "
        "wording of the same facts. Don't rewrite contact details. For a missing section give one example "
        "of what to add as a rewrite with before='(missing)'. Also return a 2-3 sentence overall verdict."
    )


_PLACEHOLDER = re.compile(r"\[[^\]]*\]")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")


def _norm(text):
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _words(text):
    return {w for w in _norm(text).split() if len(w) > 3}


def grounded(before, after, section_text, resume_skills, resume_numbers):
    """True if `after` only rewords facts that are really in the resume."""
    if before == "(missing)":
        if section_text.strip():
            return False
    else:
        if "\n" in before or len(before) > 300:
            return False
        if _norm(before)[:40] not in _norm(section_text):
            return False
        b = _words(before)
        if b and len(b & _words(after)) / len(b) < 0.3:  # drifted to a different line
            return False
        if find_skills(after) - find_skills(before) - resume_skills:
            return False
    for n in _NUMBER.findall(_PLACEHOLDER.sub("", after)):
        if n not in resume_numbers:
            return False
    return True


def _strings(items, limit):
    return [s.strip() for s in items if isinstance(s, str) and s.strip()][:limit]


def _merge(data, by_key, resume_text, years):
    """Copy usable parts of a model reply onto the cards. Returns how many sections were used."""
    resume_skills = find_skills(resume_text)
    resume_numbers = set(_NUMBER.findall(resume_text)) | {str(int(years)), str(years)}
    used = dropped = 0

    for sec in data.get("sections") or []:
        card = by_key.get(sec.get("key")) if isinstance(sec, dict) else None
        if not card:
            continue
        card.ai_strengths = _strings(sec.get("strengths", []), 3)
        card.ai_weaknesses = _strings(sec.get("weaknesses", []), 4)

        rewrites, seen = [], set()
        for r in sec.get("rewrites") or []:
            if card.key == "contact" or not isinstance(r, dict):
                continue
            before, after = str(r.get("before", "")).strip(), str(r.get("after", "")).strip()
            if not after or after == before or before in seen:
                continue
            if not grounded(before, after, card.text, resume_skills, resume_numbers):
                dropped += 1
                continue
            seen.add(before)
            rewrites.append({"before": before, "after": after})
        if rewrites:
            card.rewrites = rewrites[:3]
        used += 1

    if dropped:
        log.info("guardrail dropped %d rewrite(s) with facts not in the resume", dropped)
    return used


def enrich(cards, jd, overall, setting="auto", models=None, resume_text=""):
    """Try each provider in the chain. Returns (verdict, label), or (None, None) to keep the rules."""
    by_key = {c.key: c for c in cards}
    years = experience_years(by_key["experience"].text) if "experience" in by_key else 0

    for provider in llm.chain(setting):
        model = (models or {}).get(provider) or llm.DEFAULT_MODELS[provider]
        try:
            prompt = build_prompt(cards, jd, overall, years, small=provider == "ollama")
            data = llm.ask(provider, SYSTEM, prompt, SCHEMA, model)
        except llm.LLMError as exc:
            log.warning("%s failed (%s), trying next", provider, exc)
            continue
        if not isinstance(data, dict) or not _merge(data, by_key, resume_text, years):
            log.warning("%s reply had nothing usable, trying next", provider)
            continue

        verdict = data.get("verdict") if isinstance(data.get("verdict"), str) else ""
        if provider == "ollama":  # 3B summaries are often wrong; the rule verdict is safer
            verdict = ""
        return verdict.strip() or None, f"{llm.LABELS[provider]} ({model})"

    return None, None
