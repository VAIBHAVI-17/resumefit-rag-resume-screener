import json
import logging
import queue
import threading

from flask import (Flask, Response, flash, jsonify, redirect, render_template, request,
                   stream_with_context, url_for)

from config import Config
from screener import analyze
from screener.parser import UnreadableFile, read_file

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
log = logging.getLogger(__name__)

# Vercel serves public/ from its CDN; locally Flask serves the same files
app = Flask(__name__, static_folder="public/static", static_url_path="/static")
app.config.from_object(Config)


def _allowed(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in app.config["ALLOWED_EXT"]


def _inputs():
    resume = request.files.get("resume")
    if not resume or not resume.filename:
        raise UnreadableFile("Please upload your resume.")
    if not _allowed(resume.filename):
        raise UnreadableFile("Resume must be a PDF, DOCX or TXT file.")
    resume_text = read_file(resume.read(), resume.filename)

    jd_file = request.files.get("jd_file")
    if jd_file and jd_file.filename:
        if not _allowed(jd_file.filename):
            raise UnreadableFile("JD file must be a PDF, DOCX or TXT file.")
        jd_text = read_file(jd_file.read(), jd_file.filename)
    else:
        jd_text = request.form.get("jd_text", "").strip()
    if len(jd_text) < 80:
        raise UnreadableFile("Please paste or upload the full job description.")
    return resume_text, jd_text


def _run(resume_text, jd_text, progress=None):
    cfg = app.config
    return analyze(resume_text, jd_text, embedder=cfg["EMBEDDER"], llm=cfg["LLM_PROVIDER"],
                   models=cfg["LLM_MODELS"], ready_at=cfg["READY_SCORE"], progress=progress)


def _line(event):
    return json.dumps(event) + "\n"


def _ndjson(body, status=200):
    return Response(body, status=status, mimetype="application/x-ndjson",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def _stream(resume_text, jd_text, prev):
    """Run the analysis in a thread and stream each step to the browser as one JSON line."""
    events = queue.Queue()

    def work():
        try:
            report = _run(resume_text, jd_text, progress=lambda **e: events.put(e))
            events.put({"type": "report", "report": report})
        except Exception:
            log.exception("analysis failed")
            events.put({"type": "error", "message": "Something went wrong while analysing. Please try again."})

    threading.Thread(target=work, daemon=True).start()

    def generate():
        yield _line({"type": "step", "text": f"Read your resume ({len(resume_text.split())} words)"})
        while True:
            try:
                event = events.get(timeout=5)
            except queue.Empty:
                yield _line({"type": "ping"})  # a silent connection can get dropped while the AI works
                continue
            if event["type"] == "report":
                html = render_template("result.html", r=event["report"], jd_text=jd_text, prev=prev)
                yield _line({"type": "done", "html": html})
                return
            yield _line(event)
            if event["type"] == "error":
                return

    return _ndjson(stream_with_context(generate()))


@app.get("/")
def index():
    return render_template("index.html")


@app.post("/analyze")
def analyze_page():
    streaming = request.args.get("stream") == "1"
    try:
        resume_text, jd_text = _inputs()
    except UnreadableFile as exc:
        if streaming:
            return _ndjson(_line({"type": "error", "message": str(exc)}), status=400)
        flash(str(exc))
        return redirect(url_for("index"))

    prev = request.form.get("prev_score", type=int)  # only sent on re-scan
    if streaming:
        return _stream(resume_text, jd_text, prev)
    return render_template("result.html", r=_run(resume_text, jd_text), jd_text=jd_text, prev=prev)


@app.post("/api/analyze")
def analyze_api():
    try:
        resume_text, jd_text = _inputs()
    except UnreadableFile as exc:
        return jsonify(error=str(exc)), 400
    return jsonify(_run(resume_text, jd_text))


@app.errorhandler(413)
def too_big(_):
    message = "File is too large (max 4 MB)."
    if request.args.get("stream") == "1":
        return _ndjson(_line({"type": "error", "message": message}), status=413)
    flash(message)
    return redirect(url_for("index"))


if __name__ == "__main__":
    app.run(debug=True)
