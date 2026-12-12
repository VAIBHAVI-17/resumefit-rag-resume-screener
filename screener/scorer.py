import re

from .extract import DEGREE_NAMES, contact_info, degree_level, experience_years, find_skills, required
from .sections import SECTION_TITLES

WEIGHTS = {
    "contact": 5, "summary": 10, "skills": 25, "experience": 28,
    "projects": 15, "education": 8, "certifications": 5, "achievements": 4,
}

STRONG_VERBS = set("""
achieved analyzed architected automated boosted built championed collaborated configured
created cut decreased delivered deployed designed developed directed drove eliminated enabled
engineered established executed expanded generated grew implemented improved increased
initiated integrated introduced launched led maintained managed mentored migrated modernized
negotiated optimized orchestrated organized owned pioneered planned produced programmed
published reduced redesigned refactored resolved revamped saved scaled secured shipped
simplified spearheaded streamlined strengthened tested trained transformed upgraded won wrote
""".split())

WEAK_PHRASES = ("responsible for", "worked on", "working on", "helped", "assisted", "involved in",
                "duties included", "tasked with", "handled", "participated in", "part of")

_BULLET = re.compile(r"^[•\-\*–▪●○◦➢>]\s*")
_NUMBER = re.compile(r"\d|%|\$|₹|€|£|\bx\b", re.I)
_LINK = re.compile(r"github\.com|gitlab\.com|https?://|demo|live|deployed", re.I)
_DATES = re.compile(r"(19|20)\d{2}\s*(-|–|—|to)", re.I)


class Card:
    def __init__(self, key, text, title=None):
        self.key = key
        self.title = title or SECTION_TITLES.get(key, key.title())
        self.text = text or ""
        self.present = bool(self.text.strip())
        self.weight = WEIGHTS[key]
        self.got = self.max = 0.0
        self.strengths, self.issues, self.rewrites = [], [], []
        self.skill_gaps, self.topic_gaps = {}, {}

    def check(self, points, ratio, good, bad, fix="", topic=None):
        ratio = max(0.0, min(1.0, ratio))
        lost = points * (1 - ratio)
        self.max += points
        self.got += points - lost
        if ratio >= 0.8:
            self.strengths.append(good)
        if lost >= 1:
            self.issues.append({"text": bad, "fix": fix, "gain": lost})
            if topic:
                self.topic_gaps[topic] = self.topic_gaps.get(topic, 0) + lost

    def skill_check(self, points, jd, have, good, bad, fix):
        jd_skills = required(jd, have)
        total = sum(jd_skills.values())
        if not total:
            return
        missing = sorted((s for s in jd_skills if s not in have), key=lambda s: -jd_skills[s])
        found = [s for s in jd_skills if s in have]
        ratio = sum(jd_skills[s] for s in found) / total
        for s in missing:
            self.skill_gaps[s] = self.skill_gaps.get(s, 0) + points * jd_skills[s] / total
        good = good.format(found=", ".join(found[:8]))
        bad = bad.format(missing=", ".join(missing[:8]))
        self.check(points, ratio, good, bad, fix)

    def missing(self, why, fix, topic=None):
        self.present = False
        self.max, self.got = 100, 0
        self.issues = [{"text": f"No {self.title} section found. {why}", "fix": fix, "gain": 100.0}]
        if topic:
            self.topic_gaps[topic] = 100.0

    @property
    def score(self):
        return round(100 * self.got / self.max) if self.max else 0

    def finalize(self):
        scale = 100 / self.max if self.max else 0
        for issue in self.issues:
            issue["gain"] = round(issue["gain"] * scale, 1)
        self.issues.sort(key=lambda i: -i["gain"])
        self.skill_gaps = {k: round(v * scale, 1) for k, v in self.skill_gaps.items()}
        self.topic_gaps = {k: round(v * scale, 1) for k, v in self.topic_gaps.items()}
        return self


def bullet_lines(text):
    raw = [l.strip() for l in text.splitlines() if l.strip()]
    marked = [_BULLET.sub("", l) for l in raw if _BULLET.match(l)]
    lines = marked or [l for l in raw if not _DATES.search(l)]
    return [l for l in lines if len(l.split()) >= 5]


def starts_strong(line):
    first = re.sub(r"[^a-z]", "", line.split()[0].lower()) if line.split() else ""
    return first in STRONG_VERBS


def is_weak(line):
    return line.lower().startswith(WEAK_PHRASES)


def _pick_verb(text):
    t = text.lower()
    for keys, verb in (
        (("api", "app", "website", "service", "feature", "build", "develop", "creat"), "Built"),
        (("dashboard", "report", "analy", "data", "insight"), "Analyzed"),
        (("team", "lead", "manag", "mentor"), "Led"),
        (("automat", "script", "pipeline"), "Automated"),
        (("test", "bug", "fix", "issue"), "Resolved"),
        (("design", "ui", "ux"), "Designed"),
        (("migrat", "upgrad"), "Migrated"),
    ):
        if any(k in t for k in keys):
            return verb
    return "Delivered"


def rewrite_bullet(line):
    body = line.strip().rstrip(".")
    # "Helped the team write X" -> "Collaborated with the team to write X"
    m = re.match(r"(?:helped|assisted)\s+((?:the\s+)?[\w-]*\s*team)\s+(?:to\s+|in\s+|with\s+)?(.+)", body, re.I)
    if m:
        body = f"Collaborated with {m.group(1)} to {m.group(2)}"
        if not _NUMBER.search(body):
            body += ", [add the result, e.g. saving 5 hrs/week]"
        return body
    low = body.lower()
    for phrase in WEAK_PHRASES:
        if low.startswith(phrase):
            body = body[len(phrase):].strip(" :,-")
            break
    words = body.split()
    if words and words[0].lower().endswith("ing"):  # "building APIs" -> "APIs"
        words = words[1:]
    if words and not starts_strong(" ".join(words)):
        body = f"{_pick_verb(line)} {' '.join(words)}"
    else:
        body = " ".join(words)
    if not _NUMBER.search(body):
        body += ", [add a number: e.g. cut load time by 30% / used by 2,000+ users]"
    return body[0].upper() + body[1:]


def score_contact(header, full_text):
    card = Card("contact", header or full_text[:400], "Contact & Links")
    info = contact_info(header or full_text[:600])
    card.check(30, info["email"], "Email address is present", "No email address found",
               "Add a professional email at the top.", "personal branding")
    card.check(25, info["phone"], "Phone number is present", "No phone number found",
               "Add a phone number with country code.", "personal branding")
    card.check(25, info["linkedin"], "LinkedIn profile linked", "No LinkedIn URL",
               "Add your LinkedIn URL (customise it to linkedin.com/in/your-name).", "personal branding")
    card.check(20, info["github"], "Portfolio / GitHub linked", "No GitHub or portfolio link",
               "Link a GitHub or portfolio so recruiters can see real work.", "portfolio")
    return card


def score_summary(text, jd, emb, resume_skills):
    card = Card("summary", text)
    if not card.present:
        card.missing("Recruiters spend ~7 seconds on a resume; a 3 line summary tells them why you fit.",
                     "Add a 2-3 line summary: role + years + top 3 JD skills + one measurable win.",
                     "summary")
        return card

    words = len(text.split())
    card.check(25, 1 if 30 <= words <= 90 else 0.5 if words >= 15 else 0.2,
               f"Good length ({words} words)",
               f"Summary is {'too short' if words < 30 else 'too long'} ({words} words)",
               "Keep it between 30 and 90 words.", "summary")

    top = sorted(jd["skills"], key=lambda s: -jd["skills"][s])[:5]
    in_summary = find_skills(text)
    if top:
        hit = [s for s in top if s in in_summary]
        card.check(35, len(hit) / len(top),
                   f"Mentions key JD skills ({', '.join(hit)})",
                   f"Summary misses top JD skills: {', '.join(s for s in top if s not in hit)}",
                   "Name the JD's top skills you actually have in the first line.", "summary")

    title_words = {w for w in re.findall(r"[a-z]+", jd["title"].lower()) if len(w) > 3}
    if title_words:
        card.check(15, any(w in text.lower() for w in title_words),
                   "Aligned to the target role title", f"Doesn't mention the target role ({jd['title']})",
                   f"Open with the role you're applying for, e.g. '{jd['title']} with ...'.", "summary")

    card.check(25, emb.relevance(text, jd["text"]), "Reads relevant to this JD",
               "Summary reads generic compared to the JD",
               "Mirror the JD's language for the parts that are true for you.", "resume writing")

    if card.score < 75:
        years = experience_years(text) or None
        skills = [s for s in top if s in resume_skills][:3] or top[:3]
        card.rewrites.append({
            "before": text[:300],
            "after": (f"{jd['title'] or 'Professional'}"
                      f"{f' with {years}+ years' if years else ''} skilled in {', '.join(skills)}. "
                      "Built [project/result] that [measurable impact, e.g. reduced costs by 20%]. "
                      "Looking to bring this to [company]'s team."),
        })
    return card


def score_skills(text, jd, resume_skills):
    card = Card("skills", text)
    jd_skills = required(jd, resume_skills)
    if not card.present:
        card.missing("ATS software looks for a skills block first.",
                     "Add a Skills section grouped like 'Languages: ... | Tools: ... | Cloud: ...'.")
        for s, w in jd_skills.items():
            if s not in resume_skills:
                card.skill_gaps[s] = 100 * w / (sum(jd_skills.values()) or 1)
        return card

    listed = find_skills(text)
    card.skill_check(70, jd, resume_skills,
                     "Matches JD skills: {found}",
                     "Missing JD skills: {missing}",
                     "Learn the top missing skills (courses below) and add them only once you've used them in a project.")

    elsewhere = [s for s in jd_skills if s in resume_skills and s not in listed]
    card.check(10, 1 - len(elsewhere) / max(len(jd_skills), 1),
               "Skills section lists what the rest of the resume shows",
               f"Used in your resume but not listed under Skills: {', '.join(elsewhere)}",
               "Copy these into the Skills section so ATS keyword search finds them.")
    card.check(10, min(len(listed) / 8, 1), f"{len(listed)} recognisable skills listed",
               f"Only {len(listed)} recognisable skills listed", "List 8-15 relevant tools/skills.")
    grouped = sum(1 for l in text.splitlines() if ":" in l) >= 2
    card.check(10, grouped, "Skills are neatly grouped", "Skills are one long list",
               "Group them: Languages / Frameworks / Cloud & DevOps / Tools.", "resume writing")
    return card


def score_experience(text, jd, emb):
    card = Card("experience", text)
    if not card.present:
        card.missing("Even internships or freelance work count.",
                     "Add internships, freelance or open-source work with 3-4 bullets each.", "impact")
        for s, w in jd["skills"].items():
            card.skill_gaps[s] = 60 * w / (sum(jd["skills"].values()) or 1)
        return card

    years, need = experience_years(text), jd["years"]
    if need:
        card.check(20, years / need if years else 0.3,
                   f"~{years} yrs experience meets the {need}+ yrs asked",
                   f"JD asks {need}+ yrs, resume shows ~{years or 'unclear'} yrs",
                   "Add clear dates (Mon YYYY - Mon YYYY). Count internships and freelance work too.")

    card.skill_check(25, jd, find_skills(text),
                     "Experience shows hands-on use of: {found}",
                     "Experience never shows you using: {missing}",
                     "Mention the tools inside your bullets (what you built WITH them), not just in Skills.")

    bullets = bullet_lines(text)
    if bullets:
        quantified = sum(bool(_NUMBER.search(b)) for b in bullets)
        strong = sum(starts_strong(b) for b in bullets)
        weak = [b for b in bullets if is_weak(b)]
        card.check(20, quantified / len(bullets) / 0.5,
                   f"{quantified}/{len(bullets)} bullets have numbers",
                   f"Only {quantified}/{len(bullets)} bullets show measurable impact",
                   "Add numbers: %, time saved, users, revenue, scale. Aim for half your bullets.", "impact")
        card.check(15, strong / len(bullets) / 0.7,
                   "Bullets start with strong action verbs",
                   f"Only {strong}/{len(bullets)} bullets start with an action verb",
                   "Start each bullet with Built / Led / Reduced / Automated ...", "resume writing")
        card.check(10, 1 - 2 * len(weak) / len(bullets),
                   "No passive 'responsible for' phrasing",
                   f"{len(weak)} bullets use weak phrasing like 'responsible for' / 'worked on'",
                   "Say what you did and what changed, not what you were responsible for.", "resume writing")
        targets = weak + [b for b in bullets if b not in weak and not _NUMBER.search(b)]
        card.rewrites = [{"before": b, "after": rewrite_bullet(b)} for b in targets[:3]]
    else:
        card.check(45, 0, "", "No clear bullet points under experience",
                   "Use 3-5 bullets per role, each one action + tool + result.", "impact")

    card.check(10, emb.relevance(text, jd["text"]), "Experience is relevant to the role",
               "Experience reads unrelated to this JD", "Lead with the work most similar to this job.")
    return card


def score_projects(text, jd, emb):
    card = Card("projects", text)
    if not card.present:
        card.missing("Projects are the best proof of skills you haven't used at work yet.",
                     "Add 2-3 projects built with the JD's tech stack, each with a GitHub link.", "portfolio")
        for s, w in jd["skills"].items():
            card.skill_gaps[s] = 60 * w / (sum(jd["skills"].values()) or 1)
        return card

    titles = [l for l in text.splitlines()
              if not _BULLET.match(l.strip()) and 0 < len(l.split()) <= 12 and not l.strip().endswith(".")]
    count = max(1, len(titles))
    card.check(25, count / 2, f"{count} projects listed", "Only one project listed",
               "Show at least 2-3 projects.", "portfolio")
    card.skill_check(35, jd, find_skills(text),
                     "Projects use JD tech: {found}",
                     "No project uses: {missing}",
                     "Build one small project with these and describe it here.")
    bullets = bullet_lines(text) or [text]
    card.check(15, sum(bool(_NUMBER.search(b)) for b in bullets) / len(bullets) / 0.4,
               "Projects show outcomes", "Projects describe features, not results",
               "Add a result: accuracy, users, speed-up, stars, time saved.", "impact")
    card.check(15, bool(_LINK.search(text)), "Links to code / live demo", "No GitHub or demo links",
               "Add a GitHub or live link to every project.", "portfolio")
    card.check(10, emb.relevance(text, jd["text"]), "Projects relate to this role",
               "Projects look unrelated to this JD", "Put the most relevant project first.")
    return card


def score_education(text, jd):
    card = Card("education", text)
    if not card.present:
        card.missing("Most screeners filter on degree first.", "Add degree, college, year and CGPA/percentage.")
        return card
    level, need = degree_level(text), jd["degree"]
    card.check(40, level > 0, f"Degree found ({DEGREE_NAMES[level]})", "Couldn't find a degree name",
               "Write the degree in full, e.g. 'B.Tech in Computer Science'.")
    if need:
        card.check(30, level >= need, f"Meets the JD's {DEGREE_NAMES[need]} requirement",
                   f"JD asks for {DEGREE_NAMES[need]}; resume shows {DEGREE_NAMES[level]}",
                   "If you're pursuing it, write 'expected YYYY'. Otherwise highlight certifications.",
                   "certification")
    card.check(15, bool(re.search(r"cgpa|gpa|\d{1,2}(\.\d+)?\s*%|percentage|grade", text, re.I)),
               "Grades mentioned", "No CGPA / percentage", "Add CGPA or % if it's decent (7+/10 or 70%+).")
    card.check(15, bool(re.search(r"(19|20)\d{2}", text)), "Graduation year present", "No year mentioned",
               "Add start - end year (or 'Expected 2027').")
    return card


def score_certifications(text, jd, resume_skills):
    card = Card("certifications", text)
    jd_skills = required(jd, resume_skills)
    if not card.present:
        card.missing("Certifications quickly prove skills you can't show through work yet.",
                     "Add 1-2 certifications for the JD's key skills.")
        # missing skills first, then the strongest ones
        top = sorted(jd_skills, key=lambda s: (s in resume_skills, -jd_skills[s]))[:4]
        for s in top:
            card.skill_gaps[s] = 100 / max(len(top), 1)
        return card
    count = len([l for l in text.splitlines() if len(l.split()) >= 2])
    card.check(40, count / 2, f"{count} certifications listed", "Only one certification",
               "Aim for 2-3 relevant ones.", "certification")
    card.skill_check(60, jd, find_skills(text),
                     "Certifications relevant to JD: {found}",
                     "No certification covers: {missing}",
                     "Pick a certificate course for the most important missing skill.")
    return card


def score_achievements(text):
    card = Card("achievements", text)
    if not card.present:
        card.missing("Awards, hackathons, ranks or open-source contributions make you memorable.",
                     "Add 2-3 achievements with numbers (rank, prize, scale).", "achievements")
        return card
    items = [l for l in text.splitlines() if len(l.split()) >= 3]
    card.check(50, len(items) / 2, f"{len(items)} achievements", "Only one achievement listed",
               "List 2-4 achievements.", "achievements")
    card.check(50, sum(bool(_NUMBER.search(i)) for i in items) / max(len(items), 1),
               "Achievements are quantified", "Achievements have no numbers",
               "Add rank / % / count, e.g. 'Top 5 of 300 teams'.", "achievements")
    return card


def score_all(sections, full_text, jd, emb, on_card=None):
    resume_skills = find_skills(full_text)
    get = sections.get
    steps = [
        lambda: score_contact(get("header", ""), full_text),
        lambda: score_summary(get("summary", ""), jd, emb, resume_skills),
        lambda: score_skills(get("skills", ""), jd, resume_skills),
        lambda: score_experience(get("experience", ""), jd, emb),
        lambda: score_projects(get("projects", ""), jd, emb),
        lambda: score_education(get("education", ""), jd),
        lambda: score_certifications(get("certifications", ""), jd, resume_skills),
        lambda: score_achievements(get("achievements", "")),
    ]
    cards = []
    for step in steps:
        card = step().finalize()
        cards.append(card)
        if on_card:
            on_card(card)
    return cards, resume_skills
