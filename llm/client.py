"""Dual-provider LLM router: Gemini API primary with automatic Groq fallback."""

import logging
import sys
import time
from collections.abc import Iterator
from pathlib import Path

from groq import Groq, RateLimitError

sys.path.append(str(Path(__file__).parent.parent))
from config import (
    GEMINI_API_KEY,
    GEMINI_FALLBACK_MODEL,
    GEMINI_FAST_MODEL,
    GEMINI_MODEL,
    GROQ_API_KEY,
    GROQ_FAST_MODEL,
    GROQ_MODEL,
)

log = logging.getLogger(__name__)


def _split_system_and_contents(messages: list[dict]) -> tuple[str | None, list[dict]]:
    """Split OpenAI-style messages into Gemini system instruction and conversation turns."""
    system_parts: list[str] = []
    turns: list[dict] = []
    for msg in messages:
        role = msg.get("role", "user")
        content = str(msg.get("content", "") or "")
        if role == "system":
            system_parts.append(content)
        else:
            gemini_role = "model" if role == "assistant" else "user"
            turns.append({"role": gemini_role, "parts": [{"text": content}]})
    system_text = "\n\n".join(system_parts) if system_parts else None
    return system_text, turns


class LLMClient:
    """Unified chat completion and streaming client across Gemini and Groq free tiers."""

    def __init__(self, gemini_key: str | None = None, groq_key: str | None = None):
        self.gemini_key = (gemini_key if gemini_key is not None else GEMINI_API_KEY).strip()
        self.groq_key = (groq_key if groq_key is not None else GROQ_API_KEY).strip()

        self._gemini = None
        self._groq = None

        if self.gemini_key:
            try:
                from google import genai

                self._gemini = genai.Client(api_key=self.gemini_key)
                log.info("Gemini API configured (primary=%s, fast=%s)", GEMINI_MODEL, GEMINI_FAST_MODEL)
            except Exception as exc:
                log.warning("Gemini SDK initialization failed: %s", exc)

        if self.groq_key:
            self._groq = Groq(api_key=self.groq_key)
            log.info("Groq API configured (primary=%s, fast=%s)", GROQ_MODEL, GROQ_FAST_MODEL)

        if not self._gemini and not self._groq:
            raise ValueError(
                "No LLM API key configured. Set GEMINI_API_KEY (Google AI Studio) "
                "or GROQ_API_KEY in .env or Streamlit Secrets."
            )

    @property
    def primary_label(self) -> str:
        if self._gemini and self._groq:
            return f"Gemini {GEMINI_MODEL} (Groq fallback)"
        if self._gemini:
            return f"Gemini {GEMINI_MODEL}"
        return f"Groq {GROQ_MODEL}"

    def _gemini_config(self, system_text: str | None, temperature: float, max_tokens: int):
        from google.genai import types

        kwargs = dict(
            system_instruction=system_text,
            temperature=temperature,
            max_output_tokens=max_tokens,
        )
        try:
            kwargs["thinking_config"] = types.ThinkingConfig(thinking_level="LOW")
        except Exception:
            pass
        return types.GenerateContentConfig(**kwargs)

    def _gemini_complete(self, messages: list[dict], model: str, temperature: float, max_tokens: int) -> str:
        system_text, contents = _split_system_and_contents(messages)
        cfg = self._gemini_config(system_text, temperature, max_tokens)
        resp = self._gemini.models.generate_content(model=model, contents=contents, config=cfg)
        return (getattr(resp, "text", None) or "").strip()

    def _gemini_stream(self, messages: list[dict], model: str, temperature: float, max_tokens: int) -> Iterator[str]:
        system_text, contents = _split_system_and_contents(messages)
        cfg = self._gemini_config(system_text, temperature, max_tokens)
        for chunk in self._gemini.models.generate_content_stream(model=model, contents=contents, config=cfg):
            piece = getattr(chunk, "text", None)
            if piece:
                yield piece

    def _groq_complete(self, messages: list[dict], model: str, temperature: float, max_tokens: int) -> str:
        resp = self._groq.chat.completions.create(
            model=model,
            messages=messages,
            temperature=temperature,
            max_completion_tokens=max_tokens,
            reasoning_effort="low",
        )
        return (resp.choices[0].message.content or "").strip()

    def _groq_stream(self, messages: list[dict], model: str, temperature: float, max_tokens: int) -> Iterator[str]:
        stream = self._groq.chat.completions.create(
            model=model,
            messages=messages,
            temperature=temperature,
            max_completion_tokens=max_tokens,
            reasoning_effort="low",
            stream=True,
        )
        for chunk in stream:
            if not chunk.choices:
                continue
            delta = getattr(chunk.choices[0].delta, "content", None)
            if delta:
                yield delta

    def complete(
        self,
        messages: list[dict],
        fast: bool = False,
        temperature: float = 0.1,
        max_tokens: int = 1200,
    ) -> str:
        last_err: Exception | None = None

        if self._gemini:
            models = [GEMINI_FAST_MODEL] if fast else [GEMINI_MODEL, GEMINI_FALLBACK_MODEL]
            for m in models:
                try:
                    text = self._gemini_complete(messages, m, temperature, max_tokens)
                    if text:
                        return text
                except Exception as exc:
                    last_err = exc
                    log.warning("Gemini model '%s' failed: %s", m, exc)

        if self._groq:
            models = [GROQ_FAST_MODEL] if fast else [GROQ_MODEL, GROQ_FAST_MODEL]
            for idx, m in enumerate(models):
                try:
                    text = self._groq_complete(messages, m, temperature, max_tokens)
                    if text:
                        return text
                except RateLimitError as exc:
                    last_err = exc
                    log.warning("Groq rate limit on '%s': %s", m, exc)
                    if idx == len(models) - 1:
                        time.sleep(4)
                        text = self._groq_complete(messages, GROQ_FAST_MODEL, temperature, max_tokens)
                        if text:
                            return text
                except Exception as exc:
                    last_err = exc
                    log.warning("Groq model '%s' failed: %s", m, exc)

        if last_err:
            raise last_err
        return ""

    def stream(
        self,
        messages: list[dict],
        fast: bool = False,
        temperature: float = 0.1,
        max_tokens: int = 1200,
    ) -> Iterator[str]:
        last_err: Exception | None = None

        if self._gemini:
            models = [GEMINI_FAST_MODEL] if fast else [GEMINI_MODEL, GEMINI_FALLBACK_MODEL]
            for m in models:
                emitted = False
                try:
                    for piece in self._gemini_stream(messages, m, temperature, max_tokens):
                        emitted = True
                        yield piece
                    if emitted:
                        return
                except Exception as exc:
                    last_err = exc
                    log.warning("Gemini stream '%s' failed: %s", m, exc)
                    if emitted:
                        return

        if self._groq:
            models = [GROQ_FAST_MODEL] if fast else [GROQ_MODEL, GROQ_FAST_MODEL]
            for m in models:
                emitted = False
                try:
                    for piece in self._groq_stream(messages, m, temperature, max_tokens):
                        emitted = True
                        yield piece
                    if emitted:
                        return
                except RateLimitError as exc:
                    last_err = exc
                    log.warning("Groq stream rate limit on '%s': %s", m, exc)
                    if emitted:
                        return
                except Exception as exc:
                    last_err = exc
                    log.warning("Groq stream '%s' failed: %s", m, exc)
                    if emitted:
                        return

        if last_err:
            raise last_err


_default_client: LLMClient | None = None


def get_llm_client() -> LLMClient:
    global _default_client
    if _default_client is None:
        _default_client = LLMClient()
    return _default_client
