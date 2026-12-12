import logging
import re
import zlib

import numpy as np

log = logging.getLogger(__name__)

STOP_WORDS = frozenset("""
a about above after again against all also am an and any are as at be because been before being
below between both but by can could did do does doing down during each etc few for from further
had has have having he her here hers him his how i if in into is it its itself just me more most
my no nor not now of off on once only or other our ours out over own same she should so some such
than that the their them then there these they this those through to too under until up very was
we were what when where which while who whom why will with you your yours
""".split())

_TOKEN = re.compile(r"\b\w\w+\b")
DIM = 2 ** 15


def hash_vector(text):
    """Bag of words and word pairs, hashed into DIM buckets and scaled to length 1."""
    words = [w for w in _TOKEN.findall(text.lower()) if w not in STOP_WORDS]
    grams = words + [f"{a} {b}" for a, b in zip(words, words[1:])]
    vec = np.zeros(DIM, np.float32)
    for g in grams:
        vec[zlib.crc32(g.encode()) % DIM] += 1  # crc32 is stable across runs, unlike hash()
    norm = np.linalg.norm(vec)
    return vec / norm if norm else vec


class Embedder:
    def __init__(self, mode: str = "auto"):
        self.model = None
        if mode in ("auto", "minilm"):
            try:
                from sentence_transformers import SentenceTransformer
                self.model = SentenceTransformer("all-MiniLM-L6-v2")
            except ImportError:
                if mode == "minilm":
                    raise
                log.info("sentence-transformers not installed, using hashing embedder")

        self.name = "MiniLM (semantic)" if self.model else "Hashing (keyword)"
        # cosine values that mean "unrelated" and "very related" for each embedder
        self.calibration = (0.15, 0.65) if self.model else (0.03, 0.40)

    def encode(self, texts) -> np.ndarray:
        if isinstance(texts, str):
            texts = [texts]
        if self.model:
            return self.model.encode(list(texts), normalize_embeddings=True).astype(np.float32)
        return np.vstack([hash_vector(t) for t in texts])

    def similarity(self, a: str, b: str) -> float:
        va, vb = self.encode([a, b])
        return float(va @ vb)  # unit vectors, so dot product == cosine

    def relevance(self, a: str, b: str) -> float:
        lo, hi = self.calibration
        return float(np.clip((self.similarity(a, b) - lo) / (hi - lo), 0, 1))


class VectorStore:
    def __init__(self, embedder: Embedder):
        self.embedder = embedder
        self.items = []
        self.matrix = None

    def add(self, items, texts):
        vecs = self.embedder.encode(texts)
        self.matrix = vecs if self.matrix is None else np.vstack([self.matrix, vecs])
        self.items.extend(items)

    def search(self, query: str, k: int = 3, where=None):
        if self.matrix is None:
            return []
        scores = self.matrix @ self.embedder.encode(query)[0]
        hits = []
        for i in np.argsort(-scores):
            item = self.items[i]
            if where and not where(item):
                continue
            hits.append((item, float(scores[i])))
            if len(hits) == k:
                break
        return hits
