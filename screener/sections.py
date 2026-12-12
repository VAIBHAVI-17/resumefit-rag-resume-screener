import re

SECTION_TITLES = {
    "summary": "Summary",
    "skills": "Skills",
    "experience": "Work Experience",
    "projects": "Projects",
    "education": "Education",
    "certifications": "Certifications",
    "achievements": "Achievements",
}

ALIASES = {
    "summary": ["summary", "professional summary", "profile", "profile summary", "career summary",
                "objective", "career objective", "about me"],
    "skills": ["skills", "technical skills", "key skills", "core skills", "core competencies",
               "skills & tools", "skills and tools", "tech stack", "technologies", "competencies"],
    "experience": ["experience", "work experience", "professional experience", "employment",
                   "employment history", "work history", "internship", "internships",
                   "internship experience", "relevant experience"],
    "projects": ["projects", "personal projects", "academic projects", "key projects",
                 "project experience", "selected projects"],
    "education": ["education", "academic background", "academics", "qualifications",
                  "educational qualifications", "education & training"],
    "certifications": ["certifications", "certification", "certificates", "licenses & certifications",
                       "courses", "courses & certifications"],
    "achievements": ["achievements", "awards", "honors", "honours", "accomplishments",
                     "awards & achievements", "extracurricular", "extra-curricular activities",
                     "positions of responsibility"],
}

# longest alias first so "work experience" wins over "experience"
_LOOKUP = {alias: key for key, names in ALIASES.items() for alias in names}
_HEAD_RE = re.compile(
    r"^\s*(" + "|".join(re.escape(a) for a in sorted(_LOOKUP, key=len, reverse=True)) + r")\s*[:\-–|]?\s*(.*)$",
    re.IGNORECASE,
)


def _heading(line: str):
    m = _HEAD_RE.match(line)
    if not m:
        return None
    rest = m.group(2).strip()
    # "Skills: Python" is a heading; "Experience building APIs at scale" is a sentence
    if rest and not re.match(r"^\s*[:\-–|]", line[m.end(1):]) and len(line.split()) > 4:
        return None
    return _LOOKUP[m.group(1).lower()], rest


def split_sections(text: str) -> dict:
    sections = {"header": []}
    current = "header"

    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        hit = _heading(line) if len(line) < 60 else None
        if hit:
            current, rest = hit
            sections.setdefault(current, [])
            if rest:
                sections[current].append(rest)
        else:
            sections.setdefault(current, []).append(line)

    return {k: "\n".join(v) for k, v in sections.items() if v or k != "header"}
