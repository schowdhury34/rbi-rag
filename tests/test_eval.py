"""Unit tests for agent context capture and the modernized RAGAS evaluation pipeline."""

from unittest.mock import MagicMock

import pandas as pd
import pytest

from agent.rbi_agent import tool_node
from agent.tools import _with_excerpts


def test_agent_with_excerpts_preserves_full_text():
    long_text = "Banks must maintain CRR at the notified rate. " * 20
    results = [{"text": long_text, "metadata": {"source": "crr.pdf", "page": 3, "chunk_id": 1}}]
    sources = _with_excerpts(results)
    assert len(sources) == 1
    assert sources[0]["text"] == long_text
    assert len(sources[0]["excerpt"]) <= 323


def test_agent_tool_node_collects_deduplicated_contexts(monkeypatch):
    def fake_execute(name, args, top_k=6):
        return (
            "Circular: RBI/1 | Page: 1\nFull passage A",
            [
                {"source": "a.pdf", "page": 1, "chunk_id": 0, "excerpt": "Full passage A", "text": "Full passage A"},
                {"source": "a.pdf", "page": 1, "chunk_id": 0, "excerpt": "Full passage A", "text": "Full passage A"},
                {"source": "b.pdf", "page": 2, "chunk_id": 1, "excerpt": "Full passage B", "text": "Full passage B"},
            ],
        )

    monkeypatch.setattr("agent.rbi_agent.execute_tool_with_sources", fake_execute)

    msg = MagicMock()
    msg.tool_calls = [{"name": "vector_search", "args": {"query": "CRR"}, "id": "call_1"}]
    out = tool_node({"messages": [msg], "sources": [], "contexts": [], "tool_rounds": 0, "top_k": 6})

    assert out["contexts"] == ["Full passage A", "Full passage B"]
    assert len(out["sources"]) == 2
    assert all("text" not in s for s in out["sources"])


def test_fastembed_ragas_embeddings_wrapper():
    pytest.importorskip("ragas")
    from eval.ragas_eval import FastEmbedRagasEmbeddings

    class _StubFastEmbed:
        def query_embed(self, text):
            import numpy as np

            yield np.array([0.1, 0.2, 0.3], dtype=float)

        def embed(self, texts):
            import numpy as np

            for idx, _ in enumerate(texts):
                yield np.array([float(idx), 0.5, 1.0], dtype=float)

    emb = FastEmbedRagasEmbeddings(model=_StubFastEmbed())
    q_vec = emb.embed_query("What is CRR?")
    d_vecs = emb.embed_documents(["Doc 1", "Doc 2"])
    assert q_vec == [0.1, 0.2, 0.3]
    assert len(d_vecs) == 2
    assert d_vecs[1] == [1.0, 0.5, 1.0]


def test_cloud_judge_llm_wrapper():
    pytest.importorskip("ragas")
    from langchain_core.prompt_values import StringPromptValue
    from eval.ragas_eval import CloudJudgeLLM

    class _StubClient:
        primary_label = "StubJudge"

        def complete(self, messages, fast=False, temperature=0.01, max_tokens=2400):
            return '{"verdict": 1}'

    judge = CloudJudgeLLM(llm_client=_StubClient())
    res = judge.generate_text(StringPromptValue(text="Evaluate faithfulness"), n=2)
    assert len(res.generations[0]) == 2
    assert res.generations[0][0].text == '{"verdict": 1}'
    assert judge.is_finished(res)


def test_build_ragas_dataset_agent_uses_agent_contexts(monkeypatch):
    pytest.importorskip("ragas")
    import eval.ragas_eval as reval

    class _StubEmbedder:
        def query(self, *args, **kwargs):
            raise AssertionError("Agent eval must not run a separate plain embedder.query()")

    monkeypatch.setattr(reval, "AGENT_AVAILABLE", True)
    monkeypatch.setattr(reval, "Reranker", lambda: object())
    monkeypatch.setattr(
        reval,
        "run_agent",
        lambda q, embedder=None, reranker=None, top_k=6: {
            "answer": "CRR is maintained with RBI.",
            "sources": [{"source": "crr.pdf", "page": 4, "excerpt": "CRR excerpt"}],
            "contexts": ["Actual full passage retrieved by agent tool."],
        },
    )

    df = pd.DataFrame([{"question": "What is CRR?", "ground_truth": "Cash reserve with RBI."}])
    ds = reval.build_ragas_dataset(df, mode="agent", embedder=_StubEmbedder())
    assert ds["contexts"] == [["Actual full passage retrieved by agent tool."]]
    assert ds["answer"] == ["CRR is maintained with RBI."]
