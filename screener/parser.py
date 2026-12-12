import re
from io import BytesIO

from docx import Document
from pypdf import PdfReader


class UnreadableFile(ValueError):
    pass


def read_file(data: bytes, filename: str) -> str:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""

    try:
        if ext == "pdf":
            pages = PdfReader(BytesIO(data)).pages
            text = "\n".join(page.extract_text() or "" for page in pages)
        elif ext == "docx":
            doc = Document(BytesIO(data))
            lines = [p.text for p in doc.paragraphs]
            # some templates put skills in tables
            for table in doc.tables:
                for row in table.rows:
                    lines.append(" | ".join(cell.text for cell in row.cells))
            text = "\n".join(lines)
        elif ext == "txt":
            text = data.decode("utf-8", errors="ignore")
        else:
            raise UnreadableFile(f"Unsupported file type: .{ext or '?'}")
    except UnreadableFile:
        raise
    except Exception as exc:  # corrupt or password-protected files
        raise UnreadableFile(f"Could not read {filename}: {exc}") from exc

    text = clean(text)
    if len(text) < 50:
        raise UnreadableFile(
            "Hardly any text found. If this is a scanned PDF (an image), export it as a text PDF or DOCX."
        )
    return text


def clean(text: str) -> str:
    text = text.replace("\r", "\n").replace("•", "\n• ").replace("", "\n• ")
    text = re.sub(r"[ \t ]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return text.strip()
