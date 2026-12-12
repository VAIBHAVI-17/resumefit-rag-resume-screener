from .advisor import enrich
from .extract import DEGREE_NAMES, experience_years, parse_jd, required
from .recommender import get_embedder, recommend, search_links
from .scorer import score_all
from .sections import SECTION_TITLES, split_sections


def analyze(resume_text, jd_text, *, embedder="auto", llm="auto", models=None, ready_at=80, progress=None):
    """progress(**event) is called as each step finishes, for the live progress panel."""
    say = progress or (lambda **_: None)

    jd = parse_jd(jd_text)
    say(type="step", text=_jd_summary(jd))

    emb = get_embedder(embedder)
    sections = split_sections(resume_text)
    found = [title for key, title in SECTION_TITLES.items() if sections.get(key, "").strip()]
    say(type="step", text=f"Found {len(found)} sections: {', '.join(found) or 'none'}")

    cards, resume_skills = score_all(
        sections, resume_text, jd, emb,
        on_card=lambda c: say(type="section", text=c.title, score=c.score, present=c.present),
    )

    total_w = sum(c.weight for c in cards)
    section_part = sum(c.score * c.weight for c in cards) / total_w
    overall_fit = emb.relevance(resume_text, jd_text) * 100
    overall = round(0.9 * section_part + 0.1 * overall_fit)

    seen = set()  # avoid suggesting the same course in every section
    for c in cards:
        share = 0.9 * c.weight / total_w  # overall points per section point
        for issue in c.issues:
            issue["overall_gain"] = round(issue["gain"] * share, 1)

        kinds = {"certificate"} if c.key == "certifications" else None
        c.courses = recommend(c.skill_gaps, c.topic_gaps, mode=embedder, kinds=kinds, seen=seen)
        for course in c.courses:
            gain = min(course["gain"], 100 - c.score)
            course["projected"] = round(c.score + gain)
            course["uplift_pct"] = round(100 * gain / c.score) if c.score >= 20 else None
            course["links"] = search_links(course["teaches"][0] if course["teaches"] else c.title)

        covered = {t for x in c.courses for t in x["teaches"]}
        leftovers = sorted((s for s in c.skill_gaps if s not in covered), key=lambda s: -c.skill_gaps[s])
        c.uncovered = {s: search_links(s) for s in leftovers[:4]}

    picks = sum(len(c.courses) for c in cards)
    say(type="step", text=f"Picked {picks} courses to close your gaps")

    say(type="step", text="Writing your feedback", running=True)
    verdict, ai = enrich(cards, jd, overall, llm, models, resume_text)
    say(type="step", text=f"Overall match: {overall}/100")

    needed = required(jd, resume_skills)
    matched = sorted(s for s in needed if s in resume_skills)
    missing = sorted((s for s in needed if s not in resume_skills), key=lambda s: -needed[s])

    return {
        "overall": overall,
        "ready": overall >= ready_at,
        "ready_at": ready_at,
        "verdict": verdict or _rule_verdict(overall, ready_at, missing, jd),
        "used_llm": ai is not None,
        "ai": ai,
        "embedder": emb.name,
        "jd": {
            "title": jd["title"],
            "skills": jd["skills"],
            "years": jd["years"],
            "degree": DEGREE_NAMES[jd["degree"]] if jd["degree"] else None,
        },
        "resume_years": experience_years(sections.get("experience", "")),
        "matched_skills": matched,
        "missing_skills": missing,
        "sections": [_card_to_dict(c) for c in cards],
    }


def _card_to_dict(c):
    return {
        "key": c.key,
        "title": c.title,
        "score": c.score,
        "weight": c.weight,
        "present": c.present,
        "strengths": getattr(c, "ai_strengths", None) or c.strengths,
        "notes": getattr(c, "ai_weaknesses", []),
        "issues": c.issues,
        "rewrites": c.rewrites,
        "courses": c.courses,
        "uncovered": c.uncovered,
    }


def _jd_summary(jd):
    parts = [f"{len(jd['skills'])} skills"]
    if jd["years"]:
        parts.append(f"{jd['years']}+ years")
    if jd["degree"]:
        parts.append(DEGREE_NAMES[jd["degree"]])
    role = f" for {jd['title']}" if jd["title"] else ""
    return f"Read the job description{role}: {', '.join(parts)}"


def _rule_verdict(score, ready_at, missing, jd):
    musts = [s for s in missing if jd["skills"][s] == 3][:3]
    if score >= ready_at:
        return "Strong match for this role. Polish the small items below and apply with confidence."
    gap = f" The biggest gaps are {', '.join(musts)}." if musts else ""
    if score >= 60:
        return f"Decent match, but not yet top-of-the-pile.{gap} Fix the high-gain items first."
    return f"Weak match right now.{gap} Work through the learning plan and rewrite suggestions, then re-scan."
