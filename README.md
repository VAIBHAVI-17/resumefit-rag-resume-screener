# ResumeFit – RAG-powered resume screener (Flask)

Upload a resume (PDF/DOCX/TXT) and paste a job description. You get:

* an overall match score and a **score for every section** (contact, summary, skills, experience, projects, education, certifications, achievements)
* strengths, weaknesses and **rewritten resume lines**
* a **learning plan** per section (Coursera / Udemy / YouTube / LinkedIn Learning…) with "follow this course and build projects → this section can go up by ~X%"
* a **fix tracker**: tick fixes as you make them; at 80+ it tells you *your resume is fixed, go and apply!* Re-scan the new version to confirm.

## Run locally

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
copy .env.example .env
python app.py               # http://127.0.0.1:5000
```

Try `samples/sample_resume.txt` (~42) then `samples/sample_resume_fixed.txt` (~89) against `samples/sample_jd.txt`.

Tests: `pytest -q`

## AI feedback: the fallback chain

Scores, courses and the fix tracker always come from our own code. An AI model only writes the
wording (strengths, weaknesses, rewritten lines). The app tries providers in order and moves on
when one fails (no key, rate limit, timeout, bad reply):

```
Gemini 3.6 Flash  →  OpenRouter: NVIDIA Nemotron 3.5 Super (free)  →  Ollama (local)  →  rule engine
```

| Provider | `.env` | Cost | Notes |
|---|---|---|---|
| Gemini | `GEMINI_API_KEY` | free tier, rate-limited | free-tier data may be used by Google |
| OpenRouter | `OPENROUTER_API_KEY` | free `:free` models, ~50 req/day | free endpoints may train on data; `OPENROUTER_THINKING=low\|medium\|high` turns on reasoning (off by default, much slower) |
| Ollama | Ollama app + `ollama pull qwen2.5:3b` | free | local only; slow on a laptop CPU (`OLLAMA_CPU_ONLY=1` if the GPU crashes it) |
| Claude | `ANTHROPIC_API_KEY` | paid | used first when a key is present |

`LLM_PROVIDER=auto` uses that order; set e.g. `LLM_PROVIDER=gemini,ollama` for a custom chain or `off` for rules only.

**Guardrail:** every AI rewrite is checked and dropped if it adds a skill or number that isn't in
the resume, rewrites a line that doesn't exist, or drifts to a different line.

## Deploy to Vercel

The repo is ready for Vercel's zero-config Flask support (`app.py` exposes `app`):

* static files live in `public/static/` (served by Vercel's CDN, same `/static/...` URLs)
* `vercel.json` sets a 150 s function limit; Gemini (50 s) + OpenRouter (60 s, or 95 s with thinking on) fit inside it
* uploads are capped at 4 MB (Vercel's request limit is 4.5 MB)
* Ollama is skipped automatically on Vercel (no local model there)

```powershell
npm i -g vercel
vercel login
vercel link
vercel env add GEMINI_API_KEY production
vercel env add OPENROUTER_API_KEY production
vercel env add SECRET_KEY production
vercel deploy --prod
```

Anyone with the URL can use your free-tier quota, and their resumes are sent to the providers above.

## API

`POST /api/analyze` (multipart: `resume` file, `jd_text` or `jd_file`) → JSON report.
