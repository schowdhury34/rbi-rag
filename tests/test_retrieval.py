"""Unit tests for BM25 tokenization, RRF hybrid ranking, and filter builders."""

from retrieval.hybrid_search import BM25, HybridSearch, _is_toc_or_index
from utils.filters import by_department, by_year, combined


class _StubEmbedder:
    def query(self, text: str, top_k: int = 5, where=None):
        return [
            {
                "text": "INDEX\n1. Short Title\n2. Applicability\n3. Targets",
                "metadata": {"subject": "Priority Sector Lending 2025", "page": 2},
                "distance": 0.18,
            },
            {
                "text": "Domestic Commercial Banks must achieve 40 per cent of ANBC as Priority Sector Lending.",
                "metadata": {"subject": "Priority Sector Lending 2025", "page": 9},
                "distance": 0.21,
            },
            {
                "text": "General provisions regarding annual reporting schedules.",
                "metadata": {"subject": "Miscellaneous Circular", "page": 14},
                "distance": 0.20,
            },
        ]


def test_bm25_strips_punctuation_and_stopwords():
    bm = BM25(["MCLR is calculated monthly.", "Unrelated document text."])
    scores = bm.score("What is MCLR?")
    assert scores[0] > scores[1]

    bm_plural = BM25(["Priority sector lending targets for commercial banks.", "Unrelated circular."])
    p_scores = bm_plural.score("What is the priority sector lending target for a bank?")
    assert p_scores[0] > p_scores[1]


def test_toc_detection_and_downranking():
    assert _is_toc_or_index("Table of Contents\n1. Scope ........ 4")
    assert _is_toc_or_index(
        "| Sr. No. | Circular No. | Date | Subject |\n| --- | --- | --- | --- |\n"
        "| 1. | DPSS.CO.PD.No.1873/2008-09 | 27.04.2009 | Policy Guidelines for PPI |"
    )
    assert _is_toc_or_index(
        "| | ANNEX - I A: High PSL Credit |\n| | ANNEX - I B: Low PSL Credit |\n"
        "| | ANNEX - II: Eligible Activities |\n| | ANNEX - III: Food Processing |"
    )
    assert not _is_toc_or_index("Banks must maintain 40 per cent of ANBC.")
    assert not _is_toc_or_index(
        "| Category | Domestic Banks | RRBs |\n| --- | --- | --- |\n| Total PSL | 40% of ANBC | 75% of ANBC |"
    )

    hs = HybridSearch(embedder=_StubEmbedder(), use_reranker=False)
    results = hs.search("Priority Sector Lending targets commercial banks", top_k=2)
    assert results[0]["metadata"]["page"] == 9


def test_filter_builders():
    assert by_department("Department of Regulation") == {"department": "Department of Regulation"}
    assert by_year(2026) == {"year": "2026"}
    assert combined() is None
    assert combined(dept="Department of Regulation") == {"department": "Department of Regulation"}
    assert combined(dept="Department of Regulation", year=2026) == {
        "$and": [{"department": "Department of Regulation"}, {"year": "2026"}]
    }
