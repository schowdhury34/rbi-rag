"""Search tools exposed to the LangGraph RBI regulatory agent."""

import logging
import sys
from pathlib import Path

from langchain_core.tools import tool

sys.path.append(str(Path(__file__).parent.parent))
from ingest.embedder import Embedder
from retrieval.hybrid_search import HybridSearch
from utils.filters import by_circular_no, by_department

log = logging.getLogger(__name__)

_embedder: Embedder | None = None
_search: HybridSearch | None = None
_departments_cache: list[str] | None = None


def set_embedder(embedder: Embedder, reranker=None) -> None:
    global _embedder, _search, _departments_cache
    _embedder = embedder
    _search = HybridSearch(embedder=embedder, reranker=reranker, use_reranker=(reranker is not None))
    _departments_cache = None


def get_embedder() -> Embedder:
    global _embedder
    if _embedder is None:
        _embedder = Embedder()
    return _embedder


def get_search() -> HybridSearch:
    global _search
    if _search is None:
        _search = HybridSearch(embedder=get_embedder())
    return _search


def _excerpt(text: str, limit: int = 320) -> str:
    compact = " ".join(text.split())
    return compact[:limit] + ("..." if len(compact) > limit else "")


def _format_results(results: list[dict], label: str = "") -> str:
    if not results:
        return f"No relevant circulars found{' for ' + label if label else ''}."
    out = []
    for r in results:
        m = r["metadata"]
        out.append(
            f"Circular: {m.get('circular_no', 'N/A')} | "
            f"Date: {m.get('date', 'N/A')} | "
            f"Department: {m.get('department', 'N/A')} | "
            f"Subject: {m.get('subject', 'N/A')} | "
            f"Page: {m.get('page', 'N/A')}\n"
            f"{r['text'][:650]}"
        )
    return "\n\n---\n\n".join(out)


def _with_excerpts(results: list[dict]) -> list[dict]:
    sources = []
    for r in results:
        m = dict(r.get("metadata", {}))
        text = r.get("text", "")
        m["excerpt"] = _excerpt(text)
        m["text"] = text
        sources.append(m)
    return sources


def _resolve_department(department: str) -> str | None:
    global _departments_cache
    if _departments_cache is None:
        _departments_cache = get_embedder().get_departments()
    available = _departments_cache
    target = department.strip().lower()
    for d in available:
        if d.lower() == target:
            return d
    for d in available:
        if target in d.lower() or d.lower() in target:
            return d
    return None


def _run_vector_search(query: str, top_k: int = 5) -> tuple[str, list[dict]]:
    results = get_search().search(query, top_k=top_k)
    return _format_results(results, query), _with_excerpts(results)


def _run_department_search(query: str, department: str, top_k: int = 5) -> tuple[str, list[dict]]:
    resolved = _resolve_department(department)
    if resolved:
        results = get_search().search(query, top_k=top_k, filters=by_department(resolved))
        if results:
            return _format_results(results, resolved), _with_excerpts(results)
    results = get_search().search(f"{query} {department}", top_k=top_k)
    return _format_results(results, department), _with_excerpts(results)


def _run_circular_summary(circular_no: str, top_k: int = 6) -> tuple[str, list[dict]]:
    results = get_embedder().query(circular_no, top_k=top_k, where=by_circular_no(circular_no))
    if not results:
        results = get_search().search(circular_no, top_k=min(top_k, 5))
    return _format_results(results, circular_no), _with_excerpts(results)


@tool
def vector_search(query: str) -> str:
    """Search RBI circulars using hybrid semantic and keyword search."""
    try:
        text, _ = _run_vector_search(query)
        return text
    except Exception as exc:
        log.error("vector_search failed: %s", exc)
        return "Search failed; verify vector store connectivity."


@tool
def department_search(query: str, department: str) -> str:
    """Search RBI circulars scoped to a specific RBI department."""
    try:
        text, _ = _run_department_search(query, department)
        return text
    except Exception as exc:
        log.error("department_search failed: %s", exc)
        return f"Search failed for department: {department}"


@tool
def circular_summary(circular_no: str) -> str:
    """Look up passages from a specific circular by circular number or ID."""
    try:
        text, _ = _run_circular_summary(circular_no)
        return text
    except Exception as exc:
        log.error("circular_summary failed: %s", exc)
        return f"Could not retrieve circular: {circular_no}"


def execute_tool_with_sources(name: str, args: dict, top_k: int = 5) -> tuple[str, list[dict]]:
    try:
        if name == "vector_search":
            return _run_vector_search(args.get("query", ""), top_k=top_k)
        if name == "department_search":
            return _run_department_search(args.get("query", ""), args.get("department", ""), top_k=top_k)
        if name == "circular_summary":
            return _run_circular_summary(args.get("circular_no", ""), top_k=max(top_k, 5))
        return f"Unknown tool: {name}", []
    except Exception as exc:
        log.error("Tool %s failed: %s", name, exc)
        return f"Tool '{name}' could not complete the search.", []


ALL_TOOLS = [vector_search, department_search, circular_summary]
