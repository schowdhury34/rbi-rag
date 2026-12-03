"""RAGAS evaluation runner for local Ollama benchmarking."""

import argparse
import logging
import os
import sys
from datetime import date
from pathlib import Path

import pandas as pd
from datasets import Dataset
from langchain_community.embeddings import HuggingFaceEmbeddings
from langchain_ollama import ChatOllama
from ragas import evaluate
from ragas.executor import RunConfig
from ragas.llms import LangchainLLMWrapper
from ragas.embeddings import LangchainEmbeddingsWrapper
from ragas.metrics import (
    answer_relevancy,
    context_precision,
    context_recall,
    faithfulness,
)

sys.path.append(str(Path(__file__).parent.parent))
from ingest.embedder import Embedder
from retrieval.rag_chain import RAGChain

try:
    from agent.rbi_agent import run_agent

    AGENT_AVAILABLE = True
except Exception:
    AGENT_AVAILABLE = False
    run_agent = None

log = logging.getLogger(__name__)

EVAL_CSV = Path(__file__).parent / "eval_dataset.csv"
BENCH_DIR = Path(__file__).parent.parent / "benchmarks"
OLLAMA_MODEL = "llama3.2:1b"

os.environ["RAGAS_MAX_WAIT"] = "600"
import ragas.executor as _rex

_rex.DEFAULT_TIMEOUT = 600


def load_eval_data(split: str = "dev") -> pd.DataFrame:
    df = pd.read_csv(EVAL_CSV)
    if split == "dev":
        return df.iloc[:7].reset_index(drop=True)
    if split == "test":
        return df.iloc[7:].reset_index(drop=True)
    return df


def build_ragas_dataset(df: pd.DataFrame, mode: str) -> Dataset:
    embedder = Embedder()
    rag = RAGChain(use_rewriter=False, use_ollama=True, embedder=embedder) if mode == "rag" else None
    if mode == "agent" and not AGENT_AVAILABLE:
        raise RuntimeError("Agent mode is unavailable.")

    questions, answers, contexts, ground_truths = [], [], [], []
    for _, row in df.iterrows():
        q = row["question"]
        gt = row["ground_truth"]
        log.info("Evaluating: %s", q[:70])

        if mode == "rag":
            result = rag.answer(q, return_sources=True)
            ans = result["answer"]
            ctx = result.get("contexts") or [c["text"] for c in embedder.query(q, top_k=5)]
        else:
            result = run_agent(q, embedder=embedder)
            ans = result["answer"]
            ctx = [c["text"] for c in embedder.query(q, top_k=5)]

        questions.append(q)
        answers.append(ans)
        contexts.append(ctx)
        ground_truths.append(gt)

    return Dataset.from_dict({
        "question": questions,
        "answer": answers,
        "contexts": contexts,
        "ground_truth": ground_truths,
    })


def run_eval(mode: str = "rag", split: str = "dev", save: bool = False) -> pd.DataFrame:
    df = load_eval_data(split)
    dataset = build_ragas_dataset(df, mode)

    evaluator_llm = LangchainLLMWrapper(ChatOllama(model=OLLAMA_MODEL, temperature=0))
    ragas_emb = LangchainEmbeddingsWrapper(HuggingFaceEmbeddings(model_name="all-MiniLM-L6-v2"))
    run_config = RunConfig(timeout=600, max_retries=3, max_workers=1, max_wait=120)

    scores = evaluate(
        dataset,
        metrics=[faithfulness, answer_relevancy, context_recall, context_precision],
        llm=evaluator_llm,
        embeddings=ragas_emb,
        raise_exceptions=False,
        run_config=run_config,
    )

    results_df = scores.to_pandas()
    print(f"\nRAGAS Results | mode={mode} | split={split} | judge={OLLAMA_MODEL}")
    print("-" * 55)
    for col in ("faithfulness", "answer_relevancy", "context_recall", "context_precision"):
        print(f"  {col:<20}: {results_df[col].mean():.3f}")

    if save:
        BENCH_DIR.mkdir(exist_ok=True)
        fname = BENCH_DIR / f"eval_{mode}_{split}_{date.today().isoformat()}.csv"
        results_df.to_csv(fname, index=False)
        log.info("Saved evaluation results to %s", fname)

    return results_df


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["rag", "agent"], default="rag")
    parser.add_argument("--split", choices=["dev", "test", "all"], default="dev")
    parser.add_argument("--save", action="store_true")
    args = parser.parse_args()
    run_eval(args.mode, args.split, args.save)
