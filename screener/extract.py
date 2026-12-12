import json
import re
from datetime import date
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"


@lru_cache(maxsize=1)
def _skill_index():
    # one combined regex is far faster than one per alias
    taxonomy = json.loads((DATA / "skills.json").read_text(encoding="utf-8"))
    alias_to_skill, category = {}, {}
    for cat, skills in taxonomy.items():
        for skill, aliases in skills.items():
            category[skill] = cat
            for a in aliases:
                alias_to_skill[a.lower()] = skill

    alts = "|".join(re.escape(a) for a in sorted(alias_to_skill, key=len, reverse=True))
    # lets "c++" and "node.js" match, but not "java" inside "javascript"
    pattern = re.compile(rf"(?<![\w+#.])({alts})(?![\w+#]|\.\w)", re.IGNORECASE)
    return pattern, alias_to_skill, category


def find_skills(text: str) -> set:
    pattern, alias_to_skill, _ = _skill_index()
    return {alias_to_skill[m.group(1).lower()] for m in pattern.finditer(text)}


def skill_category(skill: str) -> str:
    return _skill_index()[2].get(skill, "other")


_MUST = re.compile(r"\b(must|required|requirements?|mandatory|minimum|essential|strong|proficien\w*|hands[- ]on)\b", re.I)
_NICE = re.compile(r"\b(nice to have|preferred|plus|bonus|good to have|desirable|familiarity)\b", re.I)


_ALT = re.compile(r"^\s*,?\s*(or|/|and/or)\s*$", re.I)


def parse_jd(jd: str) -> dict:
    """Skill weights: 3 must-have, 2 mentioned, 1 nice-to-have. Headings set the weight of lines below."""
    pattern, alias_to_skill, category = _skill_index()
    weights, alternatives, context = {}, [], None

    for line in jd.splitlines():
        if not line.strip():
            continue
        matches = list(pattern.finditer(line))
        must, nice = _MUST.search(line), _NICE.search(line)
        if not matches:
            context = 3 if must else 1 if nice else (None if line.rstrip().endswith(":") else context)
            continue

        w = 3 if must else 1 if nice else (context or 2)
        names = [alias_to_skill[m.group(1).lower()] for m in matches]
        for s in names:
            weights[s] = max(weights.get(s, 0), 1 if category[s] == "soft" else w)

        # "Flask or FastAPI": either one counts
        group = {names[0]}
        for i in range(1, len(matches)):
            if _ALT.match(line[matches[i - 1].end():matches[i].start()]):
                group.add(names[i])
            else:
                if len(group) > 1:
                    alternatives.append(group)
                group = {names[i]}
        if len(group) > 1:
            alternatives.append(group)

    return {
        "title": _guess_title(jd),
        "skills": weights,
        "alternatives": alternatives,
        "years": required_years(jd),
        "degree": degree_level(jd),
        "text": jd,
    }


def required(jd: dict, have: set) -> dict:
    """JD skills minus alternatives already covered (Flask covers "Flask or FastAPI")."""
    skills = dict(jd["skills"])
    for group in jd.get("alternatives", []):
        if group & have:
            for s in group - have:
                skills.pop(s, None)
    return skills


def _guess_title(jd: str) -> str:
    m = re.search(r"(?:job title|position|role)\s*[:\-]\s*(.+)", jd, re.I)
    if m:
        return m.group(1).strip()[:60]
    first = next((l.strip() for l in jd.splitlines() if l.strip()), "")
    return first[:60] if len(first.split()) <= 8 else ""


def required_years(text: str) -> int:
    nums = [int(n) for n in re.findall(r"(\d{1,2})\s*\+?\s*(?:-\s*\d+\s*)?(?:years?|yrs?)", text, re.I)]
    nums = [n for n in nums if n <= 25]
    return min(nums) if nums else 0


_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
_MON = r"(?:(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s*,?\s*)?"
_RANGE = re.compile(
    _MON + r"((?:19|20)\d{2})\s*(?:-|–|—|to|till)\s*" + _MON + r"((?:19|20)\d{2}|present|current|now|date|ongoing)",
    re.I,
)


def experience_years(text: str) -> float:
    """Total years from date ranges, overlapping jobs counted once."""
    today = date.today()
    spans = []
    for m1, y1, m2, y2 in _RANGE.findall(text):
        start = int(y1) * 12 + _MONTHS.get(m1[:3].lower(), 1)
        if y2.isdigit():
            end = int(y2) * 12 + _MONTHS.get(m2[:3].lower(), 12) + 1  # end month is inclusive
        else:
            end = today.year * 12 + today.month + 1
        if end > start:
            spans.append((start, end))

    total, last_end = 0, 0
    for s, e in sorted(spans):
        s = max(s, last_end)
        if e > s:
            total += e - s
            last_end = e
    return round(total / 12, 1)


_DEGREES = [
    (4, r"\bph\.?\s?d\b|\bdoctorate\b"),
    (3, r"\bmaster'?s\b|\bmaster of\b|\bm\.?\s?tech\b|\bm\.?\s?sc\b|\bmba\b|\bmca\b|\bm\.s\.|\bms in\b|\bm\.e\."),
    (2, r"\bbachelor|\bb\.?\s?tech\b|\bb\.e\.|\bb\.?\s?sc\b|\bbca\b|\bb\.s\.|\bbs in\b|\bb\.?com\b|\bundergraduate\b"),
    (1, r"\bdiploma\b|\bassociate degree\b|\bhigh school\b"),
]
DEGREE_NAMES = {0: "none", 1: "Diploma", 2: "Bachelor's", 3: "Master's", 4: "PhD"}


def degree_level(text: str) -> int:
    for level, pat in _DEGREES:
        if re.search(pat, text, re.I):
            return level
    return 0


def contact_info(text: str) -> dict:
    return {
        "email": bool(re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text)),
        "phone": bool(re.search(r"(?:\+?\d[\d\s().-]{8,}\d)", text)),
        "linkedin": "linkedin.com" in text.lower(),
        "github": bool(re.search(r"github\.com|gitlab\.com|portfolio|behance|kaggle", text, re.I)),
    }
