"""Searchable Circular Registry and index statistics page."""

import logging
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

st.set_page_config(page_title="Circular Registry - RBI RAG", layout="wide")

sys.path.append(str(Path(__file__).parent.parent.parent))
from app.styles import inject_styles
from ingest.embedder import get_shared_embedder
from utils.intent import _date_sort_key

log = logging.getLogger(__name__)
inject_styles()

st.title("Circular Registry & Index Stats")


@st.cache_data(ttl=600, show_spinner="Loading circular registry...")
def _load_registry():
    embedder = get_shared_embedder()
    return embedder.count(), embedder.get_unique_circulars(), embedder.is_cloud


try:
    chunk_count, circulars, is_cloud = _load_registry()
except Exception:
    log.exception("Failed to load circular registry")
    st.error("Unable to connect to the vector store right now. Please refresh in a moment.")
    st.stop()

df = pd.DataFrame(circulars) if circulars else pd.DataFrame()
dept_count = df["department"].nunique() if not df.empty else 0

dated = [c for c in circulars if _date_sort_key(c.get("date", ""))[1] > 0]
latest_date = max(dated, key=lambda c: _date_sort_key(c.get("date", ""))).get("date", "") if dated else ""
if latest_date:
    st.caption(f"Latest dated circular in index: **{latest_date}** | Automated weekly sync via GitHub Actions")

c1, c2, c3, c4 = st.columns(4)
c1.metric("Policies", f"{len(circulars):,}")
c2.metric("Passages", f"{chunk_count:,}")
c3.metric("Departments", f"{dept_count}")
c4.metric("Storage", "Cloud" if is_cloud else "Local")

if df.empty:
    st.info("No circulars indexed yet.")
    st.stop()

col_left, col_right = st.columns(2)
with col_left:
    st.subheader("Policies by Department")
    dept_counts = df["department"].replace("", "Other").value_counts()
    st.bar_chart(dept_counts)

with col_right:
    st.subheader("Policies by Year")
    year_series = df["year"].replace("", pd.NA).dropna().value_counts().sort_index()
    if not year_series.empty:
        st.bar_chart(year_series)
    else:
        st.caption("Year metadata unavailable.")

st.divider()
st.subheader("Browse Indexed RBI Policies")

f1, f2, f3 = st.columns([2, 1, 1])
search_term = f1.text_input("Filter by title or circular number", placeholder="e.g. KYC, Priority Sector, LRS, Basel")
dept_filter = f2.selectbox("Department", ["All"] + sorted(df["department"].dropna().unique().tolist()))
type_filter = f3.selectbox("Document Type", ["All"] + sorted(df["doc_type"].dropna().unique().tolist()))

_SEARCH_ALIASES = {
    "kyc": ["know your customer"],
    "psl": ["priority sector"],
    "lrs": ["liberalised remittance"],
    "ppi": ["prepaid payment", "pre-paid payment"],
    "ppis": ["prepaid payment", "pre-paid payment"],
    "crr": ["cash reserve ratio"],
    "slr": ["statutory liquidity ratio"],
    "alm": ["asset liability"],
    "lcr": ["liquidity coverage", "asset liability"],
    "nsfr": ["net stable funding", "asset liability"],
    "nbfc": ["non-banking financial"],
    "nbfcs": ["non-banking financial"],
    "ecb": ["external commercial borrowing"],
    "basel": ["capital adequacy"],
    "mclr": ["interest rate on advances"],
    "laf": ["liquidity adjustment", "repo"],
    "repo": ["repurchase transactions", "liquidity adjustment", "policy repo"],
    "ucb": ["urban co-operative"],
    "rrb": ["regional rural bank"],
    "sfb": ["small finance bank"],
    "hfc": ["housing finance"],
}


def _expand_search_terms(query: str) -> list[str]:
    q = query.strip().lower()
    terms = [q]
    if q in _SEARCH_ALIASES:
        terms.extend(_SEARCH_ALIASES[q])
    else:
        for token in q.split():
            if token in _SEARCH_ALIASES:
                terms.extend(_SEARCH_ALIASES[token])
    return list(dict.fromkeys(terms))


filtered = df.copy()
if search_term.strip():
    terms = _expand_search_terms(search_term)
    subj_lower = filtered["subject"].str.lower()
    circ_lower = filtered["circular_no"].str.lower()
    dept_lower = filtered["department"].str.lower()
    mask = pd.Series(False, index=filtered.index)
    for t in terms:
        mask = mask | subj_lower.str.contains(t, na=False, regex=False)
        mask = mask | circ_lower.str.contains(t, na=False, regex=False)
        mask = mask | dept_lower.str.contains(t, na=False, regex=False)
    filtered = filtered[mask]
if dept_filter != "All":
    filtered = filtered[filtered["department"] == dept_filter]
if type_filter != "All":
    filtered = filtered[filtered["doc_type"] == type_filter]

filtered["rbi_link"] = filtered["detail_url"].where(filtered["detail_url"].str.len() > 0, filtered["pdf_url"])

st.caption(f"Showing {len(filtered)} of {len(df)} indexed policies")
st.dataframe(
    filtered[["subject", "rbi_link", "circular_no", "date", "doc_type", "department"]],
    use_container_width=True,
    hide_index=True,
    column_config={
        "subject": st.column_config.TextColumn("Subject", width="large"),
        "rbi_link": st.column_config.LinkColumn("RBI Link", display_text="Open"),
        "circular_no": "Circular / ID",
        "date": "Date",
        "doc_type": "Type",
        "department": "Department",
    },
)
