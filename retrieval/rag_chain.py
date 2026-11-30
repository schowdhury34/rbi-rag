"""Multi-turn, streaming RAG pipeline grounded in RBI circular excerpts."""

import logging
import sys
from collections.abc import Iterator
from pathlib import Path

sys.path.append(str(Path(__file__).parent.parent))
from config import SYSTEM_PROMPT, TOP_K
from llm.client import LLMClient, get_llm_client
from retrieval.hybrid_search import HybridSearch
from retrieval.query_rewriter import QueryRewriter, is_followup_query
from retrieval.reranker import Reranker
from utils.intent import clean_markdown, handle_conversational_intent

log = logging.getLogger(__name__)

OLLAMA_MODEL = "mistral"


def _excerpt_snippet(text: str, limit: int = 320) -> str:
    compact = " ".join(text.split())
    return compact[:limit] + ("..." if len(compact) > limit else "")


def _attach_excerpts(chunks: list[dict]) -> list[dict]:
    sources = []
    for c in chunks:
        m = dict(c.get("metadata", {}))
        m["excerpt"] = _excerpt_snippet(c.get("text", ""))
        m["score"] = round(float(c.get("score", 0.0)), 4)
        sources.append(m)
    return sources


class RAGChain:
    def __init__(
        self,
        use_rewriter: bool = True,
        use_ollama: bool = False,
        use_reranker: bool = True,
        embedder=None,
        reranker: Reranker | None = None,
        llm_client: LLMClient | None = None,
    ):
        self.use_ollama = use_ollama
        self.ollama_llm = None
        self.llm: LLMClient | None = None

        if use_ollama:
            from langchain_ollama import ChatOllama

            self.ollama_llm = ChatOllama(model=OLLAMA_MODEL, temperature=0)
            log.info("RAGChain initialized with local Ollama (%s)", OLLAMA_MODEL)
        else:
            self.llm = llm_client or get_llm_client()
            log.info("RAGChain initialized (%s, rewriter=%s, reranker=%s)",
                     self.llm.primary_label, use_rewriter, use_reranker)

        self.search = HybridSearch(embedder=embedder, reranker=reranker, use_reranker=use_reranker)
        self.rewriter = QueryRewriter(llm=self.llm) if (use_rewriter and not use_ollama) else None

    @property
    def model_label(self) -> str:
        if self.use_ollama:
            return f"Ollama ({OLLAMA_MODEL})"
        return self.llm.primary_label if self.llm else "Not configured"

    def retrieve(
        self,
        query: str,
        top_k: int = TOP_K,
        filters: dict | None = None,
        history: list[dict] | None = None,
    ) -> list[dict]:
        search_query = self.rewriter.rewrite(query, history=history) if self.rewriter else query
        return self.search.search(search_query, top_k=top_k, filters=filters)

    def build_context(self, chunks: list[dict]) -> str:
        parts: list[str] = []
        for i, c in enumerate(chunks, 1):
            m = c["metadata"]
            header = (
                f"[Source {i}] Circular: {m.get('circular_no', 'N/A')} | "
                f"Date: {m.get('date', 'N/A')} | "
                f"Department: {m.get('department', 'N/A')} | "
                f"Subject: {m.get('subject', 'N/A')} | "
                f"Page: {m.get('page', 'N/A')}"
            )
            parts.append(f"{header}\n{c['text']}")
        return "\n\n---\n\n".join(parts)

    def _build_messages(self, query: str, context: str, history: list[dict] | None = None) -> list[dict]:
        messages: list[dict] = [{"role": "system", "content": SYSTEM_PROMPT.format(context=context)}]
        if history and is_followup_query(query):
            for msg in history[-4:]:
                role = msg.get("role")
                content = str(msg.get("content", "")).strip()
                if (
                    role in ("user", "assistant")
                    and content
                    and "could not find this in the indexed circulars" not in content.lower()
                ):
                    messages.append({"role": role, "content": content[:500]})
        messages.append({"role": "user", "content": query})
        return messages

    def generate(self, query: str, context: str, history: list[dict] | None = None) -> str:
        if self.use_ollama:
            from langchain_core.messages import HumanMessage, SystemMessage

            response = self.ollama_llm.invoke([
                SystemMessage(content=SYSTEM_PROMPT.format(context=context)),
                HumanMessage(content=query),
            ])
            return clean_markdown(str(response.content))

        messages = self._build_messages(query, context, history=history)
        text = self.llm.complete(messages, fast=False, temperature=0.1, max_tokens=1400)
        cleaned = clean_markdown(text)
        return cleaned or "I could not generate an answer from the retrieved circulars. Please try rephrasing."

    def answer(
        self,
        query: str,
        top_k: int = TOP_K,
        filters: dict | None = None,
        return_sources: bool = True,
        history: list[dict] | None = None,
    ) -> dict:
        intent_resp = handle_conversational_intent(query, embedder=self.search.embedder)
        if intent_resp is not None:
            return intent_resp

        chunks = self.retrieve(query, top_k=top_k, filters=filters, history=history)
        if not chunks:
            return {
                "answer": "I could not find this in the indexed circulars. Please check rbi.org.in for the latest circular.",
                "sources": [],
                "contexts": [],
            }

        context = self.build_context(chunks)
        ans = self.generate(query, context, history=history)
        return {
            "answer": ans,
            "sources": _attach_excerpts(chunks) if return_sources else [],
            "contexts": [c["text"] for c in chunks],
        }

    def stream_answer(
        self,
        query: str,
        top_k: int = TOP_K,
        filters: dict | None = None,
        return_sources: bool = True,
        history: list[dict] | None = None,
    ) -> tuple[Iterator[str], list[dict], list[str]]:
        """Return (token_stream, sources, contexts) for live streaming UIs."""
        intent_resp = handle_conversational_intent(query, embedder=self.search.embedder)
        if intent_resp is not None:
            def _single():
                yield intent_resp["answer"]
            return _single(), [], []

        chunks = self.retrieve(query, top_k=top_k, filters=filters, history=history)
        if not chunks:
            def _empty():
                yield "I could not find this in the indexed circulars. Please check rbi.org.in for the latest circular."
            return _empty(), [], []

        context = self.build_context(chunks)
        sources = _attach_excerpts(chunks) if return_sources else []
        contexts = [c["text"] for c in chunks]

        if self.use_ollama:
            ans = self.generate(query, context, history=history)
            def _ollama_single():
                yield ans
            return _ollama_single(), sources, contexts

        messages = self._build_messages(query, context, history=history)

        def _token_gen() -> Iterator[str]:
            for piece in self.llm.stream(messages, fast=False, temperature=0.1, max_tokens=1400):
                yield piece.replace("<br/>", "; ").replace("<br />", "; ").replace("<br>", "; ")

        return _token_gen(), sources, contexts
