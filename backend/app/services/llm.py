"""LLM providers: Ollama (local), any OpenAI-compatible API (OpenAI, Groq, OpenRouter, ...), fake (tests)."""
import json
import logging
import re
from typing import Dict, Iterator, List, Optional, Tuple

import httpx

from backend.app.config import Settings, get_settings
from backend.app.services.embeddings import ProviderError, raise_if_quota

log = logging.getLogger(__name__)

Messages = List[Dict[str, str]]

_THINK_BLOCK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
# Models that emit a reasoning ("thinking") pass we want switched off for RAG answers.
THINKING_MODEL_HINTS = ("qwen3", "deepseek-r1", "qwq", "magistral")


def strip_thinking(text: str) -> str:
    text = _THINK_BLOCK.sub("", text)
    # unterminated block (model cut off mid-thought)
    low = text.lower()
    if "<think>" in low:
        text = text[: low.index("<think>")]
    return text.strip()


class ThinkFilter:
    """Removes <think>...</think> from a token stream, even when tags are split across tokens."""

    def __init__(self) -> None:
        self.buf = ""
        self.inside = False

    def feed(self, token: str) -> str:
        self.buf += token
        out = []
        while True:
            low = self.buf.lower()
            if self.inside:
                end = low.find("</think>")
                if end == -1:
                    self.buf = self.buf[-8:]
                    break
                self.buf = self.buf[end + 8:]
                self.inside = False
            else:
                start = low.find("<think>")
                if start == -1:
                    # keep a possible partial tag at the end
                    keep = 0
                    for n in range(1, min(7, len(low)) + 1):
                        if "<think>".startswith(low[-n:]):
                            keep = n
                    out.append(self.buf[: len(self.buf) - keep])
                    self.buf = self.buf[len(self.buf) - keep:]
                    break
                out.append(self.buf[:start])
                self.buf = self.buf[start + 7:]
                self.inside = True
        return "".join(out)

    def flush(self) -> str:
        rest = "" if self.inside else self.buf
        self.buf = ""
        return rest


class LLMProvider:
    name = "base"
    model = ""

    def chat(self, messages: Messages, temperature: Optional[float] = None) -> str:
        raise NotImplementedError

    def stream(self, messages: Messages, temperature: Optional[float] = None) -> Iterator[str]:
        yield self.chat(messages, temperature)

    def health(self) -> Tuple[bool, str]:
        return True, "ok"


class OllamaProvider(LLMProvider):
    name = "ollama"

    def __init__(self, s: Settings) -> None:
        self.base = s.OLLAMA_BASE_URL.rstrip("/")
        self.model = s.OLLAMA_MODEL
        self.temperature = s.LLM_TEMPERATURE
        self.timeout = s.LLM_TIMEOUT_SECONDS
        self.send_think = any(h in self.model.lower() for h in THINKING_MODEL_HINTS)

    def _payload(self, messages: Messages, stream: bool, temperature: Optional[float]) -> dict:
        p = {
            "model": self.model,
            "messages": messages,
            "stream": stream,
            "options": {"temperature": self.temperature if temperature is None else temperature},
        }
        if self.send_think:
            p["think"] = False
        return p

    def _post(self, payload: dict):
        try:
            r = httpx.post(f"{self.base}/api/chat", json=payload, timeout=self.timeout)
            if r.status_code == 400 and "think" in r.text.lower() and "think" in payload:
                # older Ollama / model without thinking support: retry without the flag
                self.send_think = False
                payload.pop("think", None)
                r = httpx.post(f"{self.base}/api/chat", json=payload, timeout=self.timeout)
            if r.status_code == 404:
                raise ProviderError(
                    f"Ollama model '{self.model}' is not pulled. Run: ollama pull {self.model} "
                    "(or set OLLAMA_MODEL to a name from `ollama list`)"
                )
            r.raise_for_status()
            return r
        except httpx.ConnectError as exc:
            raise ProviderError(f"Cannot reach Ollama at {self.base}. Is Ollama running?") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"Ollama error: {exc}") from exc

    def chat(self, messages: Messages, temperature: Optional[float] = None) -> str:
        r = self._post(self._payload(messages, False, temperature))
        return strip_thinking(r.json().get("message", {}).get("content", ""))

    def stream(self, messages: Messages, temperature: Optional[float] = None) -> Iterator[str]:
        payload = self._payload(messages, True, temperature)
        filt = ThinkFilter()
        try:
            with httpx.stream("POST", f"{self.base}/api/chat", json=payload, timeout=self.timeout) as r:
                if r.status_code >= 400:
                    body = r.read().decode("utf-8", "ignore")
                    if r.status_code == 404:
                        raise ProviderError(
                            f"Ollama model '{self.model}' is not pulled. Run: ollama pull {self.model}")
                    if r.status_code == 400 and "think" in body.lower() and self.send_think:
                        self.send_think = False
                        yield from self.stream(messages, temperature)
                        return
                    raise ProviderError(f"Ollama error {r.status_code}: {body[:200]}")
                for line in r.iter_lines():
                    if not line:
                        continue
                    data = json.loads(line)
                    if data.get("error"):
                        raise ProviderError(f"Ollama error: {data['error']}")
                    piece = filt.feed(data.get("message", {}).get("content", ""))
                    if piece:
                        yield piece
                    if data.get("done"):
                        break
        except httpx.ConnectError as exc:
            raise ProviderError(f"Cannot reach Ollama at {self.base}. Is Ollama running?") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"Ollama error: {exc}") from exc
        tail = filt.flush()
        if tail:
            yield tail

    def list_models(self) -> List[str]:
        r = httpx.get(f"{self.base}/api/tags", timeout=5)
        r.raise_for_status()
        return [m.get("name", "") for m in r.json().get("models", [])]

    def health(self) -> Tuple[bool, str]:
        try:
            models = self.list_models()
        except httpx.HTTPError:
            return False, f"Cannot reach Ollama at {self.base}. Start Ollama (or set LLM_PROVIDER=openai)."
        wanted = self.model if ":" in self.model else f"{self.model}:latest"
        if self.model in models or wanted in models:
            return True, f"Ollama model '{self.model}' is available"
        available = ", ".join(models) or "none"
        return False, (f"Ollama is running but model '{self.model}' is not pulled. "
                       f"Run `ollama pull {self.model}` or set OLLAMA_MODEL to one of: {available}")


class OpenAICompatibleProvider(LLMProvider):
    name = "openai"

    def __init__(self, s: Settings) -> None:
        self.base = s.OPENAI_BASE_URL.rstrip("/")
        self.model = s.OPENAI_MODEL
        self.api_key = s.OPENAI_API_KEY
        self.temperature = s.LLM_TEMPERATURE
        self.timeout = s.LLM_TIMEOUT_SECONDS

    def _headers(self) -> dict:
        if not self.api_key:
            raise ProviderError("OPENAI_API_KEY is not set (required for LLM_PROVIDER=openai)")
        return {"Authorization": f"Bearer {self.api_key}"}

    def _payload(self, messages: Messages, stream: bool, temperature: Optional[float]) -> dict:
        return {"model": self.model, "messages": messages, "stream": stream,
                "temperature": self.temperature if temperature is None else temperature}

    def chat(self, messages: Messages, temperature: Optional[float] = None) -> str:
        try:
            r = httpx.post(f"{self.base}/chat/completions", headers=self._headers(),
                           json=self._payload(messages, False, temperature), timeout=self.timeout)
            r.raise_for_status()
        except httpx.HTTPStatusError as exc:
            # Free-tier quota/rate limit -> friendly shutdown message, never
            # the raw provider body (and never anything about the API key).
            raise_if_quota(exc.response.status_code, exc.response.text)
            raise ProviderError(f"LLM API error {exc.response.status_code}: {exc.response.text[:200]}") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"Cannot reach LLM API at {self.base}: {exc}") from exc
        return strip_thinking(r.json()["choices"][0]["message"].get("content") or "")

    def stream(self, messages: Messages, temperature: Optional[float] = None) -> Iterator[str]:
        filt = ThinkFilter()
        try:
            with httpx.stream("POST", f"{self.base}/chat/completions", headers=self._headers(),
                              json=self._payload(messages, True, temperature), timeout=self.timeout) as r:
                if r.status_code >= 400:
                    body = r.read().decode("utf-8", "ignore")
                    raise_if_quota(r.status_code, body)
                    raise ProviderError(f"LLM API error {r.status_code}: {body[:200]}")
                for line in r.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    payload = json.loads(data)
                    if payload.get("error"):
                        err = payload["error"]
                        err_text = err.get("message", "") if isinstance(err, dict) else str(err)
                        err_code = err.get("code") if isinstance(err, dict) else None
                        raise_if_quota(429 if str(err_code) == "429" else 0, f"{err_code} {err_text}")
                        raise ProviderError("LLM API error during streaming")
                    delta = payload["choices"][0].get("delta", {}).get("content") or ""
                    piece = filt.feed(delta)
                    if piece:
                        yield piece
        except httpx.HTTPError as exc:
            raise ProviderError(f"Cannot reach LLM API at {self.base}: {exc}") from exc
        tail = filt.flush()
        if tail:
            yield tail

    def health(self) -> Tuple[bool, str]:
        if not self.api_key:
            return False, "OPENAI_API_KEY is not set"
        try:
            r = httpx.get(f"{self.base}/models", headers=self._headers(), timeout=10)
            if r.status_code == 401:
                return False, "LLM API rejected the API key (401)"
            return True, f"LLM API reachable, model '{self.model}'"
        except httpx.HTTPError as exc:
            return False, f"Cannot reach LLM API at {self.base}: {exc}"


class FakeLLM(LLMProvider):
    """Deterministic provider for tests and offline demos: answers from the supplied context."""

    name = "fake"
    model = "fake-llm"

    def chat(self, messages: Messages, temperature: Optional[float] = None) -> str:
        system = messages[0]["content"] if messages else ""
        last = messages[-1]["content"] if messages else ""
        if "Rewrite the user's latest question" in system:
            return last.split("Latest question:")[-1].strip()
        if "You are a strict evaluator" in system:
            return json.dumps({"faithfulness": 0.9, "answer_relevancy": 0.85, "context_precision": 0.8,
                               "context_recall": 0.75, "reasoning": "fake evaluator"})
        m = re.search(r"\[(\d+)\] \(([^)]*)\)\n(.+?)(?:\n\n|\Z)", last, re.DOTALL)
        if not m:
            return "I couldn't find this in the provided documents."
        snippet = " ".join(m.group(3).split()[:30])
        return f"Based on the documents: {snippet} [1]"

    def stream(self, messages: Messages, temperature: Optional[float] = None) -> Iterator[str]:
        text = self.chat(messages, temperature)
        for word in text.split(" "):
            yield word + " "


_provider: Optional[LLMProvider] = None


def build_llm_provider(s: Settings) -> LLMProvider:
    if s.LLM_PROVIDER == "fake":
        return FakeLLM()
    if s.LLM_PROVIDER == "openai":
        return OpenAICompatibleProvider(s)
    return OllamaProvider(s)


def get_llm() -> LLMProvider:
    global _provider
    if _provider is None:
        _provider = build_llm_provider(get_settings())
    return _provider


def set_llm(p: Optional[LLMProvider]) -> None:
    global _provider
    _provider = p
