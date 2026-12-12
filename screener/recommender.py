import json
from functools import lru_cache
from urllib.parse import quote_plus

from .extract import DATA
from .vectors import Embedder, VectorStore

SEARCH_SITES = {
    "LinkedIn Learning": "https://www.linkedin.com/learning/search?keywords={}",
    "YouTube": "https://www.youtube.com/results?search_query={}+full+course",
    "Udemy": "https://www.udemy.com/courses/search/?q={}",
    "Coursera": "https://www.coursera.org/search?query={}",
}


def search_links(topic: str) -> dict:
    q = quote_plus(topic)
    return {site: url.format(q) for site, url in SEARCH_SITES.items()}


@lru_cache(maxsize=2)
def get_embedder(mode: str = "auto") -> Embedder:
    return Embedder(mode)


@lru_cache(maxsize=2)
def course_index(mode: str = "auto") -> VectorStore:
    courses = json.loads((DATA / "courses.json").read_text(encoding="utf-8"))
    store = VectorStore(get_embedder(mode))
    texts = [
        f"{c['title']}. {c['about']} Skills: {', '.join(c['skills'])}. {' '.join(c['topics'])}"
        for c in courses
    ]
    store.add(courses, texts)
    return store


def recommend(skill_gaps: dict, topic_gaps: dict, k: int = 3, mode: str = "auto",
              kinds=None, seen=None) -> list:
    """
    skill_gaps -> {"Docker": 6.0, "AWS": 4.0}   missing skill -> points it would add to the section
    topic_gaps -> {"impact": 12.0}               non-skill weakness -> points
    kinds      -> only these course kinds, e.g. {"certificate"}
    seen       -> ids already suggested in other sections (we prefer fresh ones)
    """
    seen = seen if seen is not None else set()
    if not skill_gaps and not topic_gaps:
        return []

    store = course_index(mode)
    skills, topics = set(skill_gaps), set(topic_gaps)
    query = "learn " + ", ".join(list(skill_gaps) + list(topic_gaps))

    # hybrid: vector search limited to courses that cover at least one gap
    hits = store.search(
        query, k=12,
        where=lambda c: (not kinds or c["kind"] in kinds)
        and bool(skills & set(c["skills"]) or topics & set(c["topics"])),
    )

    # greedy re-rank so the picks cover different gaps
    total = (sum(skill_gaps.values()) + sum(topic_gaps.values())) or 1
    covered = set()

    def fixes(course):
        return ((skills & set(course["skills"])) | (topics & set(course["topics"]))) - covered

    def value(hit):
        course, sim = hit
        gain = sum(skill_gaps.get(x, 0) + topic_gaps.get(x, 0) for x in fixes(course))
        return 0.75 * gain / total + 0.25 * sim - (0.2 if course["id"] in seen else 0)

    picked = []
    while hits and len(picked) < k:
        best = max(hits, key=value)
        hits.remove(best)
        course, sim = best
        new = fixes(course)
        if not new:
            continue
        covered |= new
        seen.add(course["id"])
        picked.append({
            **course,
            "teaches": sorted(new),
            "gain": round(sum(skill_gaps.get(x, 0) + topic_gaps.get(x, 0) for x in new), 1),
            "match": round(sim, 3),
        })
    return picked
