import logging

from flask import Flask, flash, jsonify, redirect, render_template, request, url_for

from config import Config
from screener import analyze
from screener.parser import UnreadableFile, read_file

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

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


def _run(resume_text, jd_text):
    cfg = app.config
    return analyze(resume_text, jd_text, embedder=cfg["EMBEDDER"], llm=cfg["LLM_PROVIDER"],
                   models=cfg["LLM_MODELS"], ready_at=cfg["READY_SCORE"])


@app.get("/")
def index():
    return render_template("index.html")


@app.post("/analyze")
def analyze_page():
    try:
        resume_text, jd_text = _inputs()
    except UnreadableFile as exc:
        flash(str(exc))
        return redirect(url_for("index"))

    report = _run(resume_text, jd_text)
    prev = request.form.get("prev_score", type=int)  # only sent on re-scan
    return render_template("result.html", r=report, jd_text=jd_text, prev=prev)


@app.post("/api/analyze")
def analyze_api():
    try:
        resume_text, jd_text = _inputs()
    except UnreadableFile as exc:
        return jsonify(error=str(exc)), 400
    return jsonify(_run(resume_text, jd_text))


@app.errorhandler(413)
def too_big(_):
    flash("File is too large (max 5 MB).")
    return redirect(url_for("index"))


if __name__ == "__main__":
    app.run(debug=True)
