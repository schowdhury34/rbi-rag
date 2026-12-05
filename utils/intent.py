"""Lightweight conversational intent routing and Markdown cleanup."""

import re
from collections import defaultdict

_GREETING_PATTERNS = [
    r"^(hi+|hello+|hey+|hlo+|yo+|namaste|greetings?)(\s+(there|bot|assistant|rbi))?$",
    r"^good\s+(morning|afternoon|evening|night)$",
    r"^how\s+are\s+you(\s+doing)?$",
    r"^(thanks|thank\s+you|thx|ty)(\s+(a\s+lot|so\s+much))?$",
    r"^(bye|goodbye|see\s+you|ok|okay|cool|great|nice)$",
]

_META_PATTERNS = [
    r"\b(what|wat)\s+(all\s+)?(do\s+)?(you|yo|u)\s+know\b",
    r"\b(what|wat)\s+can\s+(you|yo|u)\s+(do|answer|help(\s+me)?\s+with)\b",
    r"\b(who|what)\s+are\s+(you|yo|u)\b",
    r"\b(what|which)\s+(rbi\s+)?(circulars?|documents?|pdfs?|topics?|policies|data)\s+(do\s+(you|yo|u)\s+have|are\s+(indexed|available|covered))\b",
    r"\b(which|list|show(\s+me)?)\s+(all\s+)?(the\s+)?(indexed\s+)?(rbi\s+)?(circulars?|documents?|topics?|policies)\b",
    r"^(help|menu|topics|circulars)$",
]

_LATEST_PATTERNS = [
    r"\b(what|which|show|list)\b.*\b(latest|recent|newest|new)\s+(rbi\s+)?(circulars?|notifications?|directions?|updates?|policies)\b",
    r"^(latest|recent)\s+(rbi\s+)?(circulars?|notifications?|updates?)$",
]


def _normalize(text: str) -> str:
    cleaned = re.sub(r"[^\w\s]", " ", text.lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def clean_markdown(text: str) -> str:
    """Replace raw HTML <br> tags with clean Markdown."""
    if not text:
        return text
    out_lines = []
    for line in text.splitlines():
        if line.lstrip().startswith("|"):
            line = re.sub(r"\s*<br\s*/?>\s*", "; ", line, flags=re.IGNORECASE)
        else:
            line = re.sub(r"\s*<br\s*/?>\s*", "\n", line, flags=re.IGNORECASE)
        out_lines.append(line)
    return "\n".join(out_lines).strip()


def handle_conversational_intent(query: str, embedder=None) -> dict | None:
    norm = _normalize(query)
    if not norm:
        return None

    if len(norm.split()) <= 6:
        for pat in _GREETING_PATTERNS:
            if re.match(pat, norm):
                if re.match(r"^(thanks|thank\s+you|thx|ty)", norm):
                    msg = "You're welcome. Let me know if you need another RBI circular or compliance lookup."
                elif re.match(r"^(bye|goodbye|see\s+you)", norm):
                    msg = "Goodbye. Feel free to return whenever you need to check an RBI circular."
                else:
                    msg = (
                        "Hello. Ask any question about the indexed Reserve Bank of India "
                        "Master Directions, Master Circulars, or recent notifications.\n\n"
                        "You can also ask **\"What circulars do you have?\"** to view the indexed coverage."
                    )
                return {"answer": msg, "sources": [], "contexts": []}

    if len(norm.split()) <= 14:
        for pat in _LATEST_PATTERNS:
            if re.search(pat, norm):
                return {"answer": _build_latest_overview(embedder), "sources": [], "contexts": []}
        for pat in _META_PATTERNS:
            if re.search(pat, norm):
                return {"answer": _build_corpus_overview(embedder), "sources": [], "contexts": []}

    return None


_MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
}


def _date_sort_key(date_str: str) -> tuple[int, int, int]:
    s = str(date_str or "").strip()
    m = re.match(r"^(\d{1,2})[./-](\d{1,2})[./-](20\d{2})$", s)
    if m:
        return (int(m.group(3)), int(m.group(2)), int(m.group(1)))
    m2 = re.match(r"^([A-Za-z]+)\s+(\d{1,2}),?\s+(20\d{2})$", s)
    if m2 and m2.group(1).lower() in _MONTHS:
        return (int(m2.group(3)), _MONTHS[m2.group(1).lower()], int(m2.group(2)))
    ym = re.search(r"(20\d{2})", s)
    return (int(ym.group(1)), 0, 0) if ym else (0, 0, 0)


def _safe_http_url(url: str) -> str:
    val = str(url or "").strip()
    return val if val.startswith(("https://", "http://")) else ""


def _build_latest_overview(embedder=None) -> str:
    if embedder is None:
        return "Latest RBI circulars are indexed in the vector store."
    circulars = embedder.get_unique_circulars()
    ranked = sorted(circulars, key=lambda c: _date_sort_key(c.get("date", "")), reverse=True)
    dated_notifs = [c for c in ranked if _date_sort_key(c.get("date", ""))[1] > 0]
    top_items = (dated_notifs[:12] if dated_notifs else ranked[:12])

    lines = [
        f"Most recent dated circulars in the index (**{len(circulars)} total policies**):\n"
    ]
    for c in top_items:
        subj = c.get("subject") or c.get("circular_no") or c.get("source")
        dt = c.get("date") or "N/A"
        dept = c.get("department") or "RBI"
        circ = c.get("circular_no") or ""
        url = _safe_http_url(c.get("detail_url") or c.get("pdf_url") or "")
        title = f"[{subj}]({url})" if url else subj
        lines.append(f"- **{dt}** — {title} (`{circ}`, {dept})")
    lines.append("\nYou can ask about any of these circulars or browse all indexed policies on the **Circular Registry** (`stats`) page.")
    return "\n".join(lines)


def _build_corpus_overview(embedder=None) -> str:
    if embedder is None:
        return (
            "I answer regulatory and compliance questions grounded in indexed "
            "Reserve Bank of India Master Directions, Master Circulars, and notifications."
        )

    circulars = embedder.get_unique_circulars()
    chunk_count = embedder.count()
    by_dept: dict[str, list[dict]] = defaultdict(list)
    for c in circulars:
        dept = c.get("department") or "Other"
        by_dept[dept].append(c)

    lines = [
        f"Currently indexed: **{len(circulars)} RBI policy documents** "
        f"({chunk_count:,} searchable passages) across **{len(by_dept)} departments**.\n"
    ]
    for dept in sorted(by_dept.keys()):
        items = sorted(by_dept[dept], key=lambda x: (x.get("subject") or x.get("circular_no") or "").lower())
        lines.append(f"### {dept} ({len(items)})")
        for c in items[:15]:
            subj = c.get("subject") or c.get("circular_no") or c.get("source")
            dt = c.get("date")
            url = _safe_http_url(c.get("detail_url") or c.get("pdf_url") or "")
            label = f"[{subj}]({url})" if url else subj
            suffix = f" ({dt})" if dt else ""
            lines.append(f"- {label}{suffix}")
        if len(items) > 15:
            lines.append(f"- *...and {len(items) - 15} more (browse all on the Circular Registry page)*")
        lines.append("")

    lines.append(
        "Ask about any of these topics — such as KYC norms, Priority Sector Lending, CRR/SLR, "
        "LRS limits, PPIs, Digital Lending, Basel III capital ratios, MCLR, Fraud Risk Management, "
        "or NBFC Scale Based Regulation — for grounded answers with official RBI citations."
    )
    return "\n".join(lines)
