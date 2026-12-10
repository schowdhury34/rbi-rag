"""Unit tests for conversational intent routing, markdown cleanup, and LLM router helpers."""

from llm.client import _split_system_and_contents
from retrieval.query_rewriter import _preserve_acronyms, is_followup_query
from utils.intent import clean_markdown, handle_conversational_intent


class _StubEmbedder:
    def count(self):
        return 120

    def get_unique_circulars(self):
        return [
            {
                "circular_no": "MD/13141",
                "date": "2026",
                "department": "Department of Regulation",
                "subject": "Know Your Customer (KYC) Directions, 2025",
                "detail_url": "https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=13141",
                "pdf_url": "",
                "source": "MD_13141.pdf",
            }
        ]


def test_greeting_bypass_returns_empty_sources():
    resp = handle_conversational_intent("hello!", embedder=_StubEmbedder())
    assert resp is not None
    assert resp["sources"] == []
    assert "rbi" in resp["answer"].lower() or "reserve bank" in resp["answer"].lower()


def test_meta_query_lists_indexed_circulars_with_links():
    for variant in ("what you know??", "what do yo know??"):
        resp = handle_conversational_intent(variant, embedder=_StubEmbedder())
        assert resp is not None
        assert resp["sources"] == []
        assert "Know Your Customer (KYC) Directions, 2025" in resp["answer"]
        assert "rbi.org.in" in resp["answer"]


def test_latest_circulars_intent():
    resp = handle_conversational_intent("what are the latest circulars?", embedder=_StubEmbedder())
    assert resp is not None
    assert resp["sources"] == []
    assert "Know Your Customer" in resp["answer"]


def test_followup_detection_separates_new_topics():
    assert is_followup_query("What about Small Finance Banks?")
    assert is_followup_query("What is the penalty for it?")
    assert not is_followup_query("what is Cash Reserve Ratio")
    assert not is_followup_query("what is repo rate")


def test_regulatory_query_is_not_intercepted():
    resp = handle_conversational_intent("What is the LRS limit for resident individuals?")
    assert resp is None


def test_clean_markdown_removes_html_br_tags():
    raw = "| Col A | Col B |\n| --- | --- |\n| Item 1<br>Item 2 | Line 1<br/>Line 2 |\n\nNote<br />Detail"
    cleaned = clean_markdown(raw)
    assert "<br" not in cleaned.lower()
    assert "| Item 1; Item 2 | Line 1; Line 2 |" in cleaned
    assert "Note\nDetail" in cleaned


def test_split_system_and_contents():
    sys_txt, turns = _split_system_and_contents([
        {"role": "system", "content": "Be concise."},
        {"role": "user", "content": "What is CRR?"},
        {"role": "assistant", "content": "Cash Reserve Ratio."},
        {"role": "user", "content": "And SLR?"},
    ])
    assert sys_txt == "Be concise."
    assert [t["role"] for t in turns] == ["user", "model", "user"]


def test_preserve_acronyms_keeps_dropped_terms():
    assert _preserve_acronyms(
        "What are the directions for RTGS transactions?",
        "Real Time Gross Settlement transaction directions",
    ) == "Real Time Gross Settlement transaction directions RTGS"
    assert _preserve_acronyms(
        "What is the Prompt Corrective Action (PCA) framework?",
        "Prompt Corrective Action PCA framework",
    ) == "Prompt Corrective Action PCA framework"
