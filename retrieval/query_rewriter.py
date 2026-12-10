"""History-aware query condenser and abbreviation expander for RBI search."""

import logging
import re
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).parent.parent))
from llm.client import LLMClient, get_llm_client

log = logging.getLogger(__name__)

_FOLLOWUP_CUES = re.compile(
    r"\b("
    r"what about|how about|and for|and what|same for|what else|anything else|"
    r"more details?|elaborate|explain (it|that|this|more|further)|"
    r"it|its|they|them|their|this|that|these|those|above|previous|former|latter"
    r")\b",
    re.IGNORECASE,
)

STANDALONE_PROMPT = """Rewrite the user's question into one concise, self-contained search query for RBI banking circulars.
Rules:
- If recent conversation history is provided below, resolve follow-up references using that context.
- Keep ALL original acronyms intact alongside their expansions (e.g. "RTGS (Real Time Gross Settlement)", "NEFT (National Electronic Funds Transfer)", "PCA (Prompt Corrective Action)", "PSL (Priority Sector Lending)", "KYC", "MCLR", "LRS", "CRR", "SLR", "PPI", "LCR", "NSFR"). Never drop an acronym from the user's question.
- Do NOT add generic filler words like "Reserve Bank of India", "regulatory", or "circulars".
- Keep exact key terms like "policy repo rate", "Cash Reserve Ratio", "Statutory Liquidity Ratio" intact.
- Return ONLY the rewritten query as a single short phrase or sentence. Do not answer it.

{history_block}User question: {query}
Search query:"""

_ACRONYM_RE = re.compile(r"\b[A-Z]{2,6}\b")
_IGNORE_ACRONYMS = {"RBI", "USD", "INR", "AND", "THE", "FOR", "ARE", "NOT"}


def _preserve_acronyms(original: str, rewritten: str) -> str:
    """Ensure uppercase acronyms from the user query are never dropped by the rewriter."""
    orig_acronyms = [
        a for a in _ACRONYM_RE.findall(original) if a not in _IGNORE_ACRONYMS
    ]
    rewritten_upper = rewritten.upper()
    missing = [a for a in dict.fromkeys(orig_acronyms) if not re.search(rf"\b{re.escape(a)}\b", rewritten_upper)]
    if missing:
        return f"{rewritten} {' '.join(missing)}"
    return rewritten


def is_followup_query(query: str) -> bool:
    """Return True only when the query depends on prior conversation turns."""
    q = query.strip()
    if not q:
        return False
    if _FOLLOWUP_CUES.search(q):
        return True
    # Very short fragments without an explicit question stem (e.g. "Small Finance Banks?")
    words = q.split()
    if len(words) <= 3 and not re.match(r"^(what|define|explain|how|list)\b", q, re.IGNORECASE):
        return True
    return False


def _format_history(history: list[dict] | None, max_turns: int = 4) -> str:
    if not history:
        return ""
    # Skip prior abstention messages so a previous miss does not taint later queries
    filtered = [
        m for m in history[-max_turns:]
        if "could not find this in the indexed circulars" not in str(m.get("content", "")).lower()
    ]
    if not filtered:
        return ""
    lines = ["Recent conversation:"]
    for msg in filtered:
        role = "User" if msg.get("role") == "user" else "Assistant"
        snippet = str(msg.get("content", "")).strip().replace("\n", " ")[:240]
        if snippet:
            lines.append(f"{role}: {snippet}")
    return "\n".join(lines) + "\n\n" if len(lines) > 1 else ""


class QueryRewriter:
    def __init__(self, llm: LLMClient | None = None):
        self.llm = llm or get_llm_client()

    def rewrite(self, query: str, history: list[dict] | None = None) -> str:
        use_history = history if is_followup_query(query) else None
        history_block = _format_history(use_history)
        prompt = STANDALONE_PROMPT.format(history_block=history_block, query=query)
        try:
            raw = self.llm.complete(
                [{"role": "user", "content": prompt}],
                fast=True,
                temperature=0.0,
                max_tokens=200,
            )
            rewritten = raw.strip().strip('"').strip("'").strip()
            if not rewritten:
                return query
            rewritten = _preserve_acronyms(query, rewritten)
            log.info("Rewritten query: %r -> %r (followup=%s)", query, rewritten, bool(use_history))
            return rewritten
        except Exception as exc:
            log.warning("Query rewrite failed, falling back to original: %s", exc)
            return query
