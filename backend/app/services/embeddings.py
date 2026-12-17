"""Embedding providers.

- local                 : all-MiniLM-L6-v2 via ONNX Runtime (bundled with chromadb, no PyTorch needed)
- sentence-transformers : any sentence-transformers model (pip install sentence-transformers)
- openai                : any OpenAI-compatible /embeddings endpoint
- fake                  : deterministic hashing embeddings, for tests / offline demos
"""
import hashlib
import logging
import math
import re
import threading
from typing import List, Optional

import httpx

from backend.app.config import Settings, get_settings
from backend.app.services.redis_client import get_redis

log = logging.getLogger(__name__)


class ProviderError(Exception):
    """Raised when an LLM / embedding provider is unavailable or misconfigured."""


# Shown to users when the free LLM tier runs out. Deliberately contains no
# provider error text, model/account detail, or anything about the API key:
# the demo shuts down politely instead of ever going paid.
DEMO_LIMIT_MESSAGE = (
    "This free demo has reached its usage limit and is temporarily shut down. "
    "Please try again tomorrow."
)
# Shown when the owner flips DEMO_SHUTDOWN=true (manual kill switch).
DEMO_SHUTDOWN_MESSAGE = (
    "This free demo is temporarily shut down. Please try again later."
)

_QUOTA_MARKERS = (
    "rate limit", "rate_limit", "ratelimit", "quota", "too many requests",
    "tokens per day", "tokens per minute", "requests per day",
    "requests per minute", "insufficient_quota",
)


class QuotaExceededError(ProviderError):
    """Provider rate-limit/quota hit; message is always the friendly demo text."""

    def __init__(self) -> None:
        super().__init__(DEMO_LIMIT_MESSAGE)


def raise_if_quota(status_code: int, body_text: str = "") -> None:
    """Raise QuotaExceededError for a provider 429 / quota-style error body.

    Raw provider text is logged server-side only (status + a short excerpt,
    which never contains our API key) and never reaches the user.
    """
    if status_code == 429 or any(m in body_text.lower() for m in _QUOTA_MARKERS):
        log.warning("Provider quota/rate limit hit (HTTP %s): %s", status_code, body_text[:200])
        # Tell the owner (log + Audit tab + optional webhook, throttled).
        # Imported here to keep module load order simple.
        from backend.app.services.alerts import notify_owner

        notify_owner("quota_exceeded",
                     f"LLM provider quota/rate limit hit (HTTP {status_code}); "
                     "users now see the demo shutdown message.")
        raise QuotaExceededError()


class EmbeddingProvider:
    name = "base"

    def embed(self, texts: List[str]) -> List[List[float]]:
        raise NotImplementedError

    def embed_query(self, text: str) -> List[float]:
        return self.embed([text])[0]


class FakeEmbeddings(EmbeddingProvider):
    name = "fake"

    def __init__(self, dim: int = 384) -> None:
        self.dim = dim

    def embed(self, texts: List[str]) -> List[List[float]]:
        out = []
        for t in texts:
            vec = [0.0] * self.dim
            for tok in re.findall(r"[a-z0-9]+", t.lower()):
                h = int(hashlib.md5(tok.encode()).hexdigest(), 16)
                vec[h % self.dim] += 1.0
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            out.append([v / norm for v in vec])
        return out


class LocalOnnxEmbeddings(EmbeddingProvider):
    name = "local"

    def __init__(self, batch_size: int = 16) -> None:
        try:
            # Use ONNXMiniLM_L6_V2 directly, NOT DefaultEmbeddingFunction:
            # the latter constructs a brand-new ONNXMiniLM_L6_V2 (and thus
            # a new ONNX InferenceSession, ~90 MB of weights + arena) on
            # every call. Holding one instance reuses a single session for
            # the life of the process — the difference between fitting in
            # 512 MB and an OOM kill mid-indexing.
            from chromadb.utils.embedding_functions.onnx_mini_lm_l6_v2 import (
                ONNXMiniLM_L6_V2,
            )
        except Exception as exc:  # pragma: no cover
            raise ProviderError(f"Local embeddings unavailable: {exc}") from exc
        self._fn = ONNXMiniLM_L6_V2()
        self._batch_size = max(1, batch_size)
        # One session, serialised: concurrent runs would multiply the
        # activation/arena working set on small instances.
        self._lock = threading.Lock()

    def embed(self, texts: List[str]) -> List[List[float]]:
        out: List[List[float]] = []
        try:
            with self._lock:
                for i in range(0, len(texts), self._batch_size):
                    batch = texts[i:i + self._batch_size]
                    out.extend(list(map(float, v)) for v in self._fn(batch))
        except Exception as exc:
            raise ProviderError(f"Local embedding model failed (first run downloads ~80 MB): {exc}") from exc
        return out


class SentenceTransformerEmbeddings(EmbeddingProvider):
    name = "sentence-transformers"

    def __init__(self, model: str, batch_size: int = 16) -> None:
        self._batch_size = max(1, batch_size)
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as exc:
            raise ProviderError(
                "Install sentence-transformers to use EMBEDDING_PROVIDER=sentence-transformers"
            ) from exc
        self._model = SentenceTransformer(model)

    def embed(self, texts: List[str]) -> List[List[float]]:
        return self._model.encode(texts, batch_size=self._batch_size,
                                  normalize_embeddings=True).tolist()


class OpenAIEmbeddings(EmbeddingProvider):
    name = "openai"

    def __init__(self, s: Settings) -> None:
        if not s.OPENAI_API_KEY:
            raise ProviderError("OPENAI_API_KEY is required for EMBEDDING_PROVIDER=openai")
        self.url = s.OPENAI_BASE_URL.rstrip("/") + "/embeddings"
        self.model = s.OPENAI_EMBEDDING_MODEL
        self.headers = {"Authorization": f"Bearer {s.OPENAI_API_KEY}"}
        self.timeout = s.LLM_TIMEOUT_SECONDS
        self._batch_size = max(1, s.EMBED_BATCH_SIZE)

    def embed(self, texts: List[str]) -> List[List[float]]:
        out: List[List[float]] = []
        try:
            for i in range(0, len(texts), self._batch_size):
                r = httpx.post(self.url, headers=self.headers, timeout=self.timeout,
                               json={"model": self.model,
                                     "input": texts[i:i + self._batch_size]})
                r.raise_for_status()
                data = sorted(r.json()["data"], key=lambda d: d["index"])
                out.extend(d["embedding"] for d in data)
        except httpx.HTTPStatusError as exc:
            raise_if_quota(exc.response.status_code, exc.response.text)
            raise ProviderError(f"Embedding API error {exc.response.status_code}") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"Embedding API error: {exc}") from exc
        return out



class CachedEmbeddings(EmbeddingProvider):
    """Redis-backed embedding cache around another provider.

    Cache misses (and any Redis error) fall through to the wrapped
    provider, so behaviour is identical to no cache, just faster on hits.
    Final answers are never cached.
    """

    def __init__(self, inner: EmbeddingProvider, model_label: str,
                 ttl_seconds: int = 86400) -> None:
        self._inner = inner
        self.name = inner.name
        self.model = model_label
        self._ttl = ttl_seconds

    def _key(self, text: str) -> str:
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        return f"rag:emb:{self.name}:{self.model}:{digest}"

    def embed(self, texts: List[str]) -> List[List[float]]:
        import json

        client = get_redis()
        if client is None or not texts:
            return self._inner.embed(texts)
        keys = [self._key(t) for t in texts]
        try:
            cached = client.mget(keys)
        except Exception as exc:
            log.warning("Embedding cache read failed (%s); computing directly", exc)
            return self._inner.embed(texts)
        results: List[Optional[List[float]]] = [None] * len(texts)
        miss_idx = []
        for i, raw in enumerate(cached):
            if raw is None:
                miss_idx.append(i)
            else:
                try:
                    results[i] = [float(v) for v in json.loads(raw)]
                except Exception:
                    miss_idx.append(i)
        if miss_idx:
            fresh = self._inner.embed([texts[i] for i in miss_idx])
            for i, vec in zip(miss_idx, fresh):
                results[i] = vec
            try:
                pipe = client.pipeline()
                for i in miss_idx:
                    pipe.setex(keys[i], self._ttl, json.dumps(results[i]))
                pipe.execute()
            except Exception as exc:
                log.warning("Embedding cache write failed (%s)", exc)
        return [r for r in results if r is not None]


_provider: Optional[EmbeddingProvider] = None
_lock = threading.Lock()


def build_embedding_provider(s: Settings) -> EmbeddingProvider:
    p = s.EMBEDDING_PROVIDER
    if p == "fake":
        provider: EmbeddingProvider = FakeEmbeddings()
        model_label = "fake"
    elif p == "openai":
        provider = OpenAIEmbeddings(s)
        model_label = s.OPENAI_EMBEDDING_MODEL
    elif p == "sentence-transformers":
        provider = SentenceTransformerEmbeddings(s.EMBEDDING_MODEL, s.EMBED_BATCH_SIZE)
        model_label = s.EMBEDDING_MODEL
    else:
        provider = LocalOnnxEmbeddings(s.EMBED_BATCH_SIZE)
        model_label = s.EMBEDDING_MODEL
    if s.REDIS_URL:
        return CachedEmbeddings(provider, model_label, s.EMBEDDING_CACHE_TTL_SECONDS)
    return provider


def get_embedding_provider() -> EmbeddingProvider:
    global _provider
    with _lock:
        if _provider is None:
            _provider = build_embedding_provider(get_settings())
            log.info("Embedding provider ready: %s", _provider.name)
        return _provider


def set_embedding_provider(p: Optional[EmbeddingProvider]) -> None:
    global _provider
    _provider = p
