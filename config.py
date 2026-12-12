import os

from dotenv import load_dotenv

load_dotenv()


class Config:
    SECRET_KEY = os.getenv("SECRET_KEY", "dev-only-change-me")
    MAX_CONTENT_LENGTH = 4 * 1024 * 1024  # Vercel rejects request bodies over 4.5 MB
    ALLOWED_EXT = {"pdf", "docx", "txt"}

    # auto | off | comma list tried in order, e.g. gemini,openrouter,ollama
    LLM_PROVIDER = os.getenv("LLM_PROVIDER", "auto").lower()
    LLM_MODELS = {
        "claude": os.getenv("CLAUDE_MODEL", "claude-opus-5-5"),
        "gemini": os.getenv("GEMINI_MODEL", "gemini-3.6-flash"),
        "openrouter": os.getenv("OPENROUTER_MODEL", "nvidia/nemotron-3.5-super-vl:free"),
        "ollama": os.getenv("OLLAMA_MODEL", "qwen2.5:3b"),
    }
    EMBEDDER = os.getenv("EMBEDDER", "auto").lower()

    READY_SCORE = int(os.getenv("READY_SCORE", 80))
