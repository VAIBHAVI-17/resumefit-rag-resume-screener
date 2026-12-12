import io
import json
from pathlib import Path

import pytest

from app import app
from screener import analyze
from screener.extract import degree_level, experience_years, find_skills, parse_jd, required
from screener.parser import read_file
from screener.sections import split_sections

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


def load(name):
    return read_file((SAMPLES / name).read_bytes(), name)


@pytest.fixture(scope="module")
def jd():
    return (SAMPLES / "sample_jd.txt").read_text(encoding="utf-8")


def test_sections_are_detected():
    secs = split_sections(load("sample_resume.txt"))
    assert {"header", "summary", "skills", "experience", "projects", "education"} <= secs.keys()
    assert "Flask" in secs["experience"]


def test_skill_matching_respects_word_boundaries():
    assert find_skills("I know JavaScript") == {"JavaScript"}  # not Java
    assert "C++" in find_skills("Proficient in C++ and SQL")
    assert "SQL" not in find_skills("used postgresql daily") - {"PostgreSQL"}


def test_jd_or_means_either_is_fine(jd):
    parsed = parse_jd(jd)
    assert {"Flask", "FastAPI"} in parsed["alternatives"]
    assert "FastAPI" not in required(parsed, {"Flask"})
    assert parsed["skills"]["Kubernetes"] == 1  # under "Nice to have:"
    assert parsed["years"] == 2


def test_experience_years_merge_overlaps():
    text = "Jan 2020 - Dec 2020\nJun 2020 - Dec 2021"
    assert experience_years(text) == 2.0


def test_degree_has_no_false_positives():
    assert degree_level("I want to be a great engineer") == 0
    assert degree_level("B.Tech in CSE") == 2
    assert degree_level("Certified Scrum Master") == 0


def test_fixed_resume_scores_higher_and_is_ready(jd):
    before = analyze(load("sample_resume.txt"), jd, llm="off")
    after = analyze(load("sample_resume_fixed.txt"), jd, llm="off")
    assert after["overall"] > before["overall"] + 20
    assert after["ready"]
    assert not before["ready"]


def test_every_weakness_has_a_gain_and_courses_have_links(jd):
    report = analyze(load("sample_resume.txt"), jd, llm="off")
    for sec in report["sections"]:
        for issue in sec["issues"]:
            assert issue["gain"] > 0 and issue["fix"]
        for course in sec["courses"]:
            assert course["url"].startswith("https://")
            assert course["projected"] >= sec["score"]


@pytest.fixture()
def client():
    app.config.update(TESTING=True, LLM_PROVIDER="off")
    return app.test_client()


def test_home_page(client):
    assert b"Analyze my resume" in client.get("/").data


def test_analyze_page_and_rescan(client, jd):
    data = {"jd_text": jd, "resume": (io.BytesIO((SAMPLES / "sample_resume_fixed.txt").read_bytes()), "cv.txt"),
            "prev_score": "42"}
    html = client.post("/analyze", data=data, content_type="multipart/form-data").data.decode()
    assert "go and apply" in html
    assert "Previous scan 42" in html


def test_missing_resume_redirects_with_message(client, jd):
    res = client.post("/analyze", data={"jd_text": jd}, follow_redirects=True)
    assert b"Please upload your resume" in res.data


def test_api_returns_json(client, jd):
    data = {"jd_text": jd, "resume": (io.BytesIO((SAMPLES / "sample_resume.txt").read_bytes()), "cv.txt")}
    res = client.post("/api/analyze", data=data, content_type="multipart/form-data")
    assert res.status_code == 200
    assert 0 <= res.get_json()["overall"] <= 100


def _events(res):
    return [json.loads(line) for line in res.get_data(as_text=True).splitlines() if line.strip()]


def test_stream_reports_every_section_then_the_page(client, jd):
    data = {"jd_text": jd, "resume": (io.BytesIO((SAMPLES / "sample_resume_fixed.txt").read_bytes()), "cv.txt"),
            "prev_score": "42"}
    res = client.post("/analyze?stream=1", data=data, content_type="multipart/form-data")
    events = [e for e in _events(res) if e["type"] != "ping"]

    assert res.mimetype == "application/x-ndjson"
    assert events[0]["text"].startswith("Read your resume")
    sections = [e["text"] for e in events if e["type"] == "section"]
    assert sections == ["Contact & Links", "Summary", "Skills", "Work Experience",
                        "Projects", "Education", "Certifications", "Achievements"]
    assert all(0 <= e["score"] <= 100 for e in events if e["type"] == "section")
    assert events[-1]["type"] == "done"
    assert "go and apply" in events[-1]["html"] and "Previous scan 42" in events[-1]["html"]


def test_stream_sends_input_errors_as_an_event(client, jd):
    res = client.post("/analyze?stream=1", data={"jd_text": jd})
    assert res.status_code == 400
    assert _events(res) == [{"type": "error", "message": "Please upload your resume."}]


def test_progress_marks_missing_sections(jd):
    seen = []
    analyze(read_file((SAMPLES / "sample_resume.txt").read_bytes(), "r.txt"), jd, llm="off",
            progress=lambda **e: seen.append(e))
    missing = {e["text"] for e in seen if e["type"] == "section" and not e["present"]}
    assert missing == {"Certifications", "Achievements"}
    assert any(e["text"].startswith("Overall match") for e in seen)
