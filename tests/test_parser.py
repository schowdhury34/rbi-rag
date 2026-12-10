"""Unit tests for PDF table extraction, text cleaning, and running-header stripping."""

from ingest.pdf_parser import (
    _bridge_cross_page_tables,
    _strip_repeated_headers_footers,
    _table_to_markdown,
    clean_text,
)


def test_clean_text_preserves_mid_table_numbers():
    raw = "6\n\nTotal Priority Sector\n40\nper cent of ANBC\n\n12"
    cleaned = clean_text(raw)
    assert "40" in cleaned
    assert "per cent of ANBC" in cleaned
    # Leading/trailing page numbers removed
    assert not cleaned.startswith("6\n")
    assert not cleaned.endswith("\n12")


def test_clean_text_preserves_rbi_mid_sentence():
    raw = "RESERVE BANK OF INDIA\nPrior approval of Reserve Bank of India is required."
    cleaned = clean_text(raw)
    assert cleaned == "Prior approval of Reserve Bank of India is required."


def test_strip_repeated_headers_removes_running_title_after_page_one():
    header = "Master Directions - Priority Sector Lending - 2025"
    pages = [
        {"page_num": i, "text": f"{header}\n{i}\nSubstantive body text for page {i}."}
        for i in range(1, 7)
    ]
    cleaned = _strip_repeated_headers_footers(pages)
    assert header in cleaned[0]["text"]
    for p in cleaned[1:]:
        assert header not in p["text"]
        assert f"Substantive body text for page {p['page_num']}." in p["text"]


def test_table_to_markdown_formats_grid():
    rows = [
        ["Category", "Domestic Banks", "RRBs"],
        ["Total PSL", "40% of ANBC", "75% of ANBC"],
        ["Agriculture", "18% of ANBC", "18% of ANBC"],
    ]
    md = _table_to_markdown(rows)
    assert "| Category | Domestic Banks | RRBs |" in md
    assert "| --- | --- | --- |" in md
    assert "| Total PSL | 40% of ANBC | 75% of ANBC |" in md


def test_bridge_cross_page_tables_carries_heading_past_footnotes():
    pages = [
        {
            "page_num": 8,
            "text": (
                "7. Targets/Sub-targets for Priority sector\n\n"
                "7.1 The targets and sub-targets set under priority sector lending are as below:\n\n"
                "5 Substituted vide Amendment Directions, 2026\n\n"
                "6 (i) Contingent liabilities do not form part of priority sector achievement."
            ),
        },
        {
            "page_num": 9,
            "text": "| Categories | Domestic Commercial Banks |\n| --- | --- |\n| Total Priority Sector | 40 per cent of ANBC |",
        },
    ]
    bridged = _bridge_cross_page_tables(pages)
    assert "7. Targets/Sub-targets for Priority sector" in bridged[1]["text"]
    assert "7.1 The targets and sub-targets" in bridged[1]["text"]
    assert "5 Substituted" not in bridged[1]["text"]
    assert "| Total Priority Sector | 40 per cent of ANBC |" in bridged[1]["text"]


def test_bridge_cross_page_tables_handles_multipage_table_and_skips_prose():
    pages = [
        {
            "page_num": 2,
            "text": (
                "C. Breach of any risk threshold may result in invocation of PCA.\n\n"
                "| PCA matrix - Parameters, indicators and risk thresholds | |\n| --- | --- |\n| Capital | CRAR |"
            ),
        },
        {
            "page_num": 3,
            "text": "| Parameter | Risk Threshold 1 |\n| --- | --- |\n| Asset Quality | >=6.0% |",
        },
        {
            "page_num": 4,
            "text": "Normal prose paragraph starting page 4 without a leading table.",
        },
    ]
    bridged = _bridge_cross_page_tables(pages)
    assert "PCA matrix - Parameters, indicators and risk thresholds" in bridged[1]["text"]
    assert "Breach of any risk threshold" in bridged[1]["text"]
    assert bridged[2]["text"] == pages[2]["text"]
