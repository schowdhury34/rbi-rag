"""Searchable Circular Registry and index statistics page."""

import sys
from pathlib import Path

import pandas as pd
import streamlit as st

st.set_page_config(page_title="Circular Registry - RBI RAG", layout="wide")

sys.path.append(str(Path(__file__).parent.parent.parent))
from ingest.embedder import get_shared_embedder

st.title("Circular Registry & Index Stats")

try:
    embedder = get_shared_embedder()
    chunk_count = embedder.count()
    circulars = embedder.get_unique_circulars()
except Exception as exc:
    st.error(f"Could not connect to vector store: {exc}")
    st.stop()

df = pd.DataFrame(circulars) if circulars else pd.DataFrame()
dept_count = df["department"].nunique() if not df.empty else 0
storage_mode = "Qdrant Cloud" if embedder.is_cloud else "Local Qdrant"

c1, c2, c3, c4 = st.columns(4)
c1.metric("Policies", f"{len(circulars):,}")
c2.metric("Passages", f"{chunk_count:,}")
c3.metric("Departments", f"{dept_count}")
c4.metric("Storage", "Cloud" if embedder.is_cloud else "Local")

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

filtered = df.copy()
if search_term.strip():
    q = search_term.strip().lower()
    mask = (
        filtered["subject"].str.lower().str.contains(q, na=False)
        | filtered["circular_no"].str.lower().str.contains(q, na=False)
    )
    filtered = filtered[mask]
if dept_filter != "All":
    filtered = filtered[filtered["department"] == dept_filter]
if type_filter != "All":
    filtered = filtered[filtered["doc_type"] == type_filter]

filtered["rbi_link"] = filtered["detail_url"].where(filtered["detail_url"].str.len() > 0, filtered["pdf_url"])

st.caption(f"Showing {len(filtered)} of {len(df)} indexed policies")
st.dataframe(
    filtered[["circular_no", "date", "doc_type", "department", "subject", "rbi_link"]],
    use_container_width=True,
    hide_index=True,
    column_config={
        "circular_no": "Circular / ID",
        "date": "Date",
        "doc_type": "Type",
        "department": "Department",
        "subject": "Subject",
        "rbi_link": st.column_config.LinkColumn("RBI Link", display_text="Open"),
    },
)
