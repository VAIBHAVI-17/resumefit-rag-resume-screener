from pathlib import Path

import pytest

from screener import advisor, analyze, llm
from screener.parser import read_file

SAMPLES = Path(__file__).resolve().parent.parent / "samples"
RESUME = read_file((SAMPLES / "sample_resume.txt").read_bytes(), "r.txt")
JD = (SAMPLES / "sample_jd.txt").read_text(encoding="utf-8")


@pytest.fixture(autouse=True)
def fresh_limits():
    llm._resting.clear()
    yield
    llm._resting.clear()


def test_rate_limited_provider_is_skipped_until_reset(monkeypatch):
    from google.genai import errors

    def fake_generate(self, **kw):
        raise errors.ClientError(429, {"error": {"code": 429, "message": "quota",
                                                 "details": [{"retryDelay": "69933s"}]}})

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr("google.genai.models.Models.generate_content", fake_generate)
    with pytest.raises(llm.LLMError, match="rate limit"):
        llm.ask("gemini", "sys", "prompt", advisor.SCHEMA)

    assert not llm.is_available("gemini")  # no 2 s wasted on the next request
    assert llm._resting["gemini"] - llm.time.monotonic() > 69000
    monkeypatch.setattr(llm.time, "monotonic", lambda: llm._resting["gemini"] + 1)
    assert llm.is_available("gemini")  # back once the quota resets


def test_chain_keeps_order_and_skips_unavailable(monkeypatch):
    monkeypatch.setattr(llm, "is_available", lambda p: p in {"gemini", "openrouter", "ollama"})
    assert llm.chain("auto") == ["gemini", "openrouter", "ollama"]
    assert llm.chain("ollama, gemini") == ["ollama", "gemini"]
    assert llm.chain("claude") == []
    assert llm.chain("off") == []
    assert llm.chain("gemini,typo") == ["gemini"]


def test_openrouter_needs_a_key(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    assert not llm.is_available("openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    assert llm.is_available("openrouter")


def test_openrouter_request_enforces_schema(monkeypatch):
    sent = {}

    def fake_post(url, body, headers=None, timeout=60):
        sent.update(url=url, body=body, headers=headers)
        return {"choices": [{"finish_reason": "stop", "message": {"content": '{"verdict": "ok", "sections": []}'}}]}

    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setattr(llm, "_post", fake_post)
    assert llm.ask("openrouter", "sys", "prompt", advisor.SCHEMA) == {"verdict": "ok", "sections": []}
    assert sent["body"]["model"] == "nvidia/nemotron-3.5-super-vl:free"
    assert sent["body"]["response_format"]["json_schema"]["strict"] is True
    assert sent["body"]["provider"] == {"require_parameters": True}
    assert sent["headers"]["Authorization"] == "Bearer test-key"


@pytest.mark.parametrize("setting, reasoning, max_tokens", [
    (None, {"enabled": False}, 8000),
    ("bogus", {"enabled": False}, 8000),
    ("High", {"effort": "high", "exclude": True}, 16000),
])
def test_openrouter_thinking_setting(monkeypatch, setting, reasoning, max_tokens):
    sent = {}

    def fake_post(url, body, headers=None, timeout=60):
        sent.update(body=body, timeout=timeout)
        return {"choices": [{"finish_reason": "stop", "message": {"content": '{"verdict": "ok", "sections": []}'}}]}

    if setting is None:
        monkeypatch.delenv("OPENROUTER_THINKING", raising=False)
    else:
        monkeypatch.setenv("OPENROUTER_THINKING", setting)
    monkeypatch.setattr(llm, "_post", fake_post)
    llm.ask("openrouter", "sys", "prompt", advisor.SCHEMA)
    assert sent["body"]["reasoning"] == reasoning
    assert sent["body"]["max_tokens"] == max_tokens
    assert sent["timeout"] == (60 if max_tokens == 8000 else 95)


def test_openrouter_rate_limit_becomes_llm_error(monkeypatch):
    import io
    import urllib.error

    def fake_post(*a, **k):
        raise urllib.error.HTTPError("u", 429, "Too Many Requests", {}, io.BytesIO(b"{}"))

    monkeypatch.setattr(llm, "_post", fake_post)
    with pytest.raises(llm.LLMError, match="limit"):
        llm.ask("openrouter", "sys", "prompt", advisor.SCHEMA)


def test_gemini_needs_a_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    assert not llm.is_available("gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    assert llm.is_available("gemini")


def test_parse_digs_json_out_of_chatty_reply():
    assert llm._parse('Sure! Here it is:\n{"verdict": "ok", "sections": []}\nHope it helps') == {
        "verdict": "ok", "sections": []}
    with pytest.raises(llm.LLMError):
        llm._parse("no json here")


def test_schema_cleanup_for_gemini():
    cleaned = llm._without(advisor.SCHEMA, "additionalProperties")
    assert "additionalProperties" not in str(cleaned)
    assert cleaned["required"] == ["verdict", "sections"]


SECTION = "• Responsible for building REST APIs for the internal HR portal using Flask"
SKILLS = {"Flask", "REST API", "SQL", "Python"}
NUMBERS = {"1,200", "2023"}


def test_guardrail_accepts_honest_rewrite():
    assert advisor.grounded("Responsible for building REST APIs for the internal HR portal using Flask",
                            "Built REST APIs for the internal HR portal using Flask, cutting [X%] of manual work",
                            SECTION, SKILLS, NUMBERS)


@pytest.mark.parametrize("after", [
    "Built REST APIs for the internal HR portal using Flask, Docker and AWS",   # new skills
    "Built REST APIs for the internal HR portal using Flask for 5,000 users",   # invented number
    "Led a team of engineers shipping invoices to customers",                   # different line
])
def test_guardrail_rejects_made_up_facts(after):
    assert not advisor.grounded("Responsible for building REST APIs for the internal HR portal using Flask",
                                after, SECTION, SKILLS, NUMBERS)


def test_guardrail_rejects_multi_line_blocks():
    block = "Software Engineer Intern - ABC\nJun 2023 - Dec 2023\n• Responsible for building REST APIs"
    assert not advisor.grounded(block, block.replace("Responsible for building", "Built"),
                                block, SKILLS, NUMBERS | {"2023"})


def test_guardrail_rejects_lines_not_in_resume():
    assert not advisor.grounded("Managed AWS infrastructure for 3 teams", "Owned AWS infra",
                                SECTION, SKILLS, NUMBERS)


def _fake(reply):
    def ask(provider, system, prompt, schema, model):
        assert "<job_description>" in prompt and "SECTION key=" in prompt
        return reply
    return ask


def test_ai_feedback_is_merged_and_hallucinations_dropped(monkeypatch):
    monkeypatch.setattr(llm, "is_available", lambda p: p == "gemini")
    monkeypatch.setattr(llm, "ask", _fake({
        "verdict": "Solid Flask base, missing cloud skills.",
        "sections": [{
            "key": "experience",
            "strengths": ["Real API work in Flask"],
            "weaknesses": ["Few measurable results"],
            "rewrites": [
                {"before": "Worked on fixing bugs in the payroll module",
                 "after": "Fixed bugs in the payroll module, cutting payroll errors by [X%]"},
                {"before": "Worked on fixing bugs in the payroll module",
                 "after": "Fixed 500 bugs in the payroll module on AWS"},  # duplicate + invented
            ],
        }],
    }))
    report = analyze(RESUME, JD, llm="auto", models={"gemini": "test-model"})
    exp = next(s for s in report["sections"] if s["key"] == "experience")

    assert report["ai"] == "Gemini (test-model)"
    assert report["verdict"] == "Solid Flask base, missing cloud skills."
    assert exp["notes"] == ["Few measurable results"]
    assert exp["rewrites"] == [{"before": "Worked on fixing bugs in the payroll module",
                                "after": "Fixed bugs in the payroll module, cutting payroll errors by [X%]"}]


def test_small_model_keeps_rule_verdict_and_short_prompt(monkeypatch):
    seen = {}

    def ask(provider, system, prompt, schema, model):
        seen["prompt"] = prompt
        return {"verdict": "Projects section is missing.", "sections": [
            {"key": "summary", "strengths": [], "weaknesses": ["Too generic"], "rewrites": []}]}

    monkeypatch.setattr(llm, "is_available", lambda p: p == "ollama")
    monkeypatch.setattr(llm, "ask", ask)
    report = analyze(RESUME, JD, llm="ollama")

    assert report["ai"] == "Ollama (qwen2.5:3b)"
    assert report["verdict"] != "Projects section is missing."  # rule verdict kept
    assert "key=contact" not in seen["prompt"]  # small models only see the key sections


def test_chain_moves_on_when_a_provider_fails(monkeypatch):
    calls = []

    def ask(provider, system, prompt, schema, model):
        calls.append(provider)
        if provider == "gemini":
            raise llm.LLMError("Gemini rate limit reached")
        if provider == "openrouter":
            return {"verdict": "x", "sections": [{"key": "nonsense"}]}  # nothing usable
        return {"verdict": "", "sections": [
            {"key": "summary", "strengths": ["Short"], "weaknesses": [], "rewrites": []}]}

    monkeypatch.setattr(llm, "is_available", lambda p: p in {"gemini", "openrouter", "ollama"})
    monkeypatch.setattr(llm, "ask", ask)
    report = analyze(RESUME, JD, llm="gemini,openrouter,ollama")

    assert calls == ["gemini", "openrouter", "ollama"]
    assert report["ai"] == "Ollama (qwen2.5:3b)"


def test_whole_chain_failing_falls_back_to_rules(monkeypatch):
    def boom(*args):
        raise llm.LLMError("down")

    monkeypatch.setattr(llm, "is_available", lambda p: p in {"gemini", "openrouter"})
    monkeypatch.setattr(llm, "ask", boom)
    report = analyze(RESUME, JD, llm="auto")
    assert report["ai"] is None
    assert report["verdict"].startswith("Weak match")
