"""OpenAI embeddings with an on-disk cache for catalog rows.

Product vectors are computed once and cached (keyed by model + text hash),
so at query time only the user's query is embedded. Any API failure raises
EmbeddingUnavailable; the search service then falls back to keyword-only.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

MODEL = "text-embedding-3-small"
CACHE_PATH = Path(__file__).resolve().parents[2] / ".cache" / "embeddings.json"
TIMEOUT_S = 10.0


class EmbeddingUnavailable(RuntimeError):
    """The embedding API could not be reached or returned an error."""


def _key(text: str) -> str:
    return hashlib.sha256(f"{MODEL}\n{text}".encode()).hexdigest()


def _unit(vectors: list[list[float]]) -> np.ndarray:
    arr = np.asarray(vectors, dtype=np.float32)
    return arr / np.linalg.norm(arr, axis=1, keepdims=True)


class Embedder:
    def __init__(self, cache_path: Path = CACHE_PATH):
        self._cache_path = cache_path
        self._cache: dict[str, list[float]] = {}
        if cache_path.exists():
            self._cache = json.loads(cache_path.read_text())
        self._sync = None
        self._async = None

    # Clients are created lazily so the app starts without a key and simply
    # runs keyword-only.
    def _clients(self):
        if self._sync is None:
            if not os.environ.get("OPENAI_API_KEY"):
                raise EmbeddingUnavailable("OPENAI_API_KEY not set")
            from openai import AsyncOpenAI, OpenAI
            self._sync = OpenAI(timeout=TIMEOUT_S, max_retries=1)
            self._async = AsyncOpenAI(timeout=TIMEOUT_S, max_retries=1)
        return self._sync, self._async

    def embed_documents(self, texts: list[str]) -> np.ndarray:
        """Unit vectors for catalog texts, served from cache where possible."""
        missing = [t for t in texts if _key(t) not in self._cache]
        if missing:
            sync, _ = self._clients()
            try:
                resp = sync.embeddings.create(model=MODEL, input=missing)
            except Exception as exc:  # network, auth, quota, timeout
                raise EmbeddingUnavailable(str(exc)) from exc
            for text, item in zip(missing, resp.data):
                self._cache[_key(text)] = item.embedding
            self._cache_path.parent.mkdir(parents=True, exist_ok=True)
            self._cache_path.write_text(json.dumps(self._cache))
        return _unit([self._cache[_key(t)] for t in texts])

    async def aembed_query(self, text: str) -> np.ndarray:
        """Unit vector for one query. Genuinely async: awaits network I/O."""
        _, client = self._clients()
        try:
            resp = await client.embeddings.create(model=MODEL, input=[text])
        except Exception as exc:
            raise EmbeddingUnavailable(str(exc)) from exc
        return _unit([resp.data[0].embedding])[0]

    def embed_query(self, text: str) -> np.ndarray:
        sync, _ = self._clients()
        try:
            resp = sync.embeddings.create(model=MODEL, input=[text])
        except Exception as exc:
            raise EmbeddingUnavailable(str(exc)) from exc
        return _unit([resp.data[0].embedding])[0]
