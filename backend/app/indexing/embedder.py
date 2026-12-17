"""Text -> vector. Two interchangeable backends behind one function, chosen by settings.embedding_backend:

  fastembed  BAAI/bge-small-en-v1.5 (384-d, ONNX, runs locally, no API key, ~130MB downloaded once)
  hash       deterministic hashed bag of words/bigrams (384-d). Used by tests and as an offline fallback.
             It only matches shared words, so it is NOT a semantic model; production uses fastembed.

`model_id()` is stored on every chunk so a model change is detectable (and invalidates cached answers).
"""
import hashlib
import math
import re
import threading

from app.config import settings

DIM = 384
_TOKEN = re.compile(r"[a-z0-9]+")
_lock = threading.Lock()
_fast = None


def model_id() -> str:
    return "bge-small-en-v1.5" if settings.embedding_backend == "fastembed" else "hash-384"


def _hash_embed(text: str) -> list[float]:
    toks = _TOKEN.findall(text.lower())
    grams = toks + [a + "_" + b for a, b in zip(toks, toks[1:])]
    v = [0.0] * DIM
    for g in grams:
        h = int.from_bytes(hashlib.blake2b(g.encode(), digest_size=8).digest(), "big")
        v[h % DIM] += 1.0 if (h >> 63) & 1 else -1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def _fastembed():
    global _fast
    with _lock:
        if _fast is None:
            from fastembed import TextEmbedding
            _fast = TextEmbedding("BAAI/bge-small-en-v1.5")
        return _fast


def embed_documents(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []
    if settings.embedding_backend == "hash":
        return [_hash_embed(t) for t in texts]
    return [[float(x) for x in v] for v in _fastembed().embed(texts, batch_size=32)]


def embed_query(text: str) -> list[float]:
    """bge models expect an instruction prefix on the query side only."""
    if settings.embedding_backend == "hash":
        return _hash_embed(text)
    q = "Represent this sentence for searching relevant passages: " + text
    return [float(x) for x in next(iter(_fastembed().embed([q])))]
