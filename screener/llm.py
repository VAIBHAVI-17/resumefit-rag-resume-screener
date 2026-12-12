import json
import logging
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

log = logging.getLogger(__name__)

DEFAULT_MODELS = {
    "claude": "claude-opus-5-5",
    "gemini": "gemini-3.6-flash",
    "openrouter": "nvidia/nemotron-3.5-super-vl:free",
    "ollama": "qwen2.5:3b",
}
LABELS = {"claude": "Claude", "gemini": "Gemini", "openrouter": "OpenRouter", "ollama": "Ollama"}
DEFAULT_CHAIN = ("claude", "gemini", "openrouter", "ollama")

_broken = set()  # rejected keys, skipped until restart
_resting = {}  # provider -> monotonic time it may be tried again (after a 429)


class LLMError(RuntimeError):
    pass


def _rest(provider, seconds):
    """Rate-limited: skip this provider until the limit resets instead of
    knocking on the same closed door on every request."""
    seconds = max(1, int(seconds))
    _resting[provider] = time.monotonic() + seconds
    h, m = divmod(seconds // 60, 60)
    log.warning("%s rate-limited, skipping it for %dh%02dm", provider, h, m)


def _ollama_url():
    return os.getenv("OLLAMA_URL", "http://localhost:11434").rstrip("/")


def _ollama_running():
    try:
        with urllib.request.urlopen(_ollama_url() + "/api/version", timeout=3):
            return True
    except OSError:
        return False


def is_available(name):
    if name in _broken or _resting.get(name, 0) > time.monotonic():
        return False
    if name == "claude":
        return bool(os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN")
                    or (Path.home() / ".config" / "anthropic").exists())
    if name == "gemini":
        return bool(os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY"))
    if name == "openrouter":
        return bool(os.getenv("OPENROUTER_API_KEY"))
    if name == "ollama":
        return _ollama_running()
    return False


def chain(setting="auto"):
    """Providers to try in order. setting: auto | off | comma list like 'gemini,openrouter'."""
    setting = (setting or "auto").strip().lower()
    if setting == "off":
        return []
    names = DEFAULT_CHAIN if setting == "auto" else [s.strip() for s in setting.split(",") if s.strip()]
    unknown = [n for n in names if n not in LABELS]
    if unknown:
        log.warning("unknown LLM provider(s) ignored: %s", ", ".join(unknown))
    return [n for n in names if n in LABELS and is_available(n)]


def ask(provider, system, prompt, schema, model=None):
    model = model or DEFAULT_MODELS[provider]
    fn = {"claude": _claude, "gemini": _gemini, "openrouter": _openrouter, "ollama": _ollama}[provider]
    return fn(system, prompt, schema, model)


def _claude(system, prompt, schema, model):
    import anthropic

    try:
        client = anthropic.Anthropic(max_retries=1, timeout=90)
        resp = client.beta.messages.create(
            model=model,
            max_tokens=16000,
            system=system,
            messages=[{"role": "user", "content": prompt}],
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": schema}},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
    except anthropic.AuthenticationError as exc:
        _broken.add("claude")
        raise LLMError("Claude rejected the API key") from exc
    except anthropic.APIError as exc:
        raise LLMError(f"Claude call failed: {exc}") from exc

    if resp.stop_reason in ("refusal", "max_tokens"):
        raise LLMError(f"Claude stopped early ({resp.stop_reason})")
    return _parse(next((b.text for b in resp.content if b.type == "text"), ""))


def _gemini(system, prompt, schema, model):
    from google import genai
    from google.genai import errors, types

    client = genai.Client(api_key=os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY"))
    config = types.GenerateContentConfig(
        system_instruction=system,
        temperature=0.3,
        response_mime_type="application/json",
        response_json_schema=_without(schema, "additionalProperties"),
        # one try, 50 s max, so a slow Gemini still leaves time for the next provider
        http_options=types.HttpOptions(timeout=50_000, retry_options=types.HttpRetryOptions(attempts=1)),
    )
    try:
        resp = client.models.generate_content(model=model, contents=prompt, config=config)
    except errors.ClientError as exc:
        if exc.code in (401, 403) or "API key not valid" in str(exc):
            _broken.add("gemini")
            raise LLMError("Gemini rejected the API key") from exc
        if exc.code == 429:
            # Google says when to come back, e.g. 'retryDelay': '69933s' for the daily cap
            wait = re.search(r"retryDelay\W+(\d+)", str(exc))
            _rest("gemini", wait.group(1) if wait else 60)
            raise LLMError("Gemini rate limit reached") from exc
        raise LLMError(f"Gemini call failed: {exc}") from exc
    except errors.APIError as exc:
        raise LLMError(f"Gemini call failed: {exc}") from exc
    return _parse(resp.text or "")


def _openrouter_thinking():
    """OPENROUTER_THINKING = off | low | medium | high. Off by default: Nemotron
    burns 5-7k hidden tokens when it thinks, ~5x slower for the same JSON."""
    level = os.getenv("OPENROUTER_THINKING", "off").strip().lower()
    if level not in ("low", "medium", "high"):
        return {"enabled": False}, 8000, 60
    # thinking shares max_tokens with the answer, so give it room or the JSON gets cut off.
    # 95 s: real runs took 35-55 s, and Gemini's 50 s + this must stay under Vercel's 150 s
    return {"effort": level, "exclude": True}, 16000, 95


def _openrouter(system, prompt, schema, model):
    reasoning, max_tokens, timeout = _openrouter_thinking()
    body = {
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
        "temperature": 0.3,
        "max_tokens": max_tokens,
        "reasoning": reasoning,
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "resume_feedback", "strict": True, "schema": schema},
        },
        # only route to hosts that actually enforce the schema
        "provider": {"require_parameters": True},
    }
    headers = {"Authorization": f"Bearer {os.getenv('OPENROUTER_API_KEY')}"}
    try:
        data = _post("https://openrouter.ai/api/v1/chat/completions", body, headers, timeout=timeout)
    except urllib.error.HTTPError as exc:
        detail = exc.read()[:300].decode(errors="ignore")
        if exc.code == 401:
            _broken.add("openrouter")
            raise LLMError("OpenRouter rejected the API key") from exc
        if exc.code == 429:
            retry_after = (exc.headers or {}).get("Retry-After", "")
            _rest("openrouter", retry_after if retry_after.isdigit() else 60)
            raise LLMError("OpenRouter free-model limit reached") from exc
        if exc.code == 404 and "data policy" in detail:
            raise LLMError("OpenRouter: free model blocked by your privacy settings "
                           "(allow free-model training at openrouter.ai/settings/privacy)") from exc
        raise LLMError(f"OpenRouter error {exc.code}: {detail}") from exc
    except OSError as exc:
        raise LLMError(f"OpenRouter not reachable: {exc}") from exc

    if "error" in data:
        raise LLMError(f"OpenRouter error: {data['error']}")
    choice = (data.get("choices") or [{}])[0]
    if choice.get("finish_reason") == "length":
        raise LLMError("OpenRouter reply was cut off")
    return _parse((choice.get("message") or {}).get("content") or "")


# MX230-class laptop GPUs crash Ollama's engine; the CPU is slow but stable
_ollama_cpu_only = os.getenv("OLLAMA_CPU_ONLY", "0") == "1"


def _ollama(system, prompt, schema, model):
    global _ollama_cpu_only
    try:
        return _ollama_call(system, prompt, schema, model)
    except LLMError as exc:
        if "process has terminated" not in str(exc) or _ollama_cpu_only:
            raise
        log.warning("Ollama crashed on the GPU, retrying on CPU")
        _ollama_cpu_only = True
        return _ollama_call(system, prompt, schema, model)


def _ollama_call(system, prompt, schema, model):
    options = {"temperature": 0.2, "num_ctx": 8192, "num_predict": 1500}
    if _ollama_cpu_only:
        options["num_gpu"] = 0
    body = {
        "model": model,
        "stream": False,
        "format": schema,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
        "options": options,
    }
    try:
        data = _post(_ollama_url() + "/api/chat", body, timeout=600)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise LLMError(f"Ollama model '{model}' not found, run: ollama pull {model}") from exc
        raise LLMError(f"Ollama error {exc.code}: {exc.read()[:200]!r}") from exc
    except OSError as exc:
        raise LLMError(f"Ollama not reachable at {_ollama_url()}: {exc}") from exc
    return _parse(data.get("message", {}).get("content", ""))


def _post(url, body, headers=None, timeout=60):
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _parse(text):
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)  # small models sometimes wrap the JSON in prose
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                pass
    raise LLMError("Model reply was not valid JSON")


def _without(schema, key):
    if isinstance(schema, dict):
        return {k: _without(v, key) for k, v in schema.items() if k != key}
    if isinstance(schema, list):
        return [_without(v, key) for v in schema]
    return schema
