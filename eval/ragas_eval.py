"""RAGAS evaluation runner using ONNX FastEmbed embeddings and cloud or local LLM judges."""

import argparse
import asyncio
import logging
import os
import sys
import warnings
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd
from datasets import Dataset
from fastembed import TextEmbedding
from langchain_core.callbacks import Callbacks
from langchain_core.outputs import Generation, LLMResult
from langchain_core.prompt_values import PromptValue
from ragas import evaluate
from ragas.embeddings import BaseRagasEmbeddings
from ragas.executor import RunConfig
from ragas.llms import BaseRagasLLM

with warnings.catch_warnings():
    warnings.simplefilter("ignore", DeprecationWarning)
    from ragas.metrics import (
        answer_relevancy,
        context_precision,
        context_recall,
        faithfulness,
    )

sys.path.append(str(Path(__file__).parent.parent))
from config import (
    EMBEDDING_MODEL,
    GEMINI_FAST_MODEL,
    GROQ_API_KEY,
    GROQ_FAST_MODEL,
    TOP_K,
)
from ingest.embedder import Embedder
from llm.client import LLMClient
from retrieval.rag_chain import RAGChain
from retrieval.reranker import Reranker
from utils.logger import setup_logging

try:
    from agent.rbi_agent import run_agent

    AGENT_AVAILABLE = True
except Exception:
    AGENT_AVAILABLE = False
    run_agent = None

log = logging.getLogger(__name__)

EVAL_CSV = Path(__file__).parent / "eval_dataset.csv"
BENCH_DIR = Path(__file__).parent.parent / "benchmarks"
OLLAMA_JUDGE_MODEL = "llama3.2:1b"
METRICS = ["faithfulness", "answer_relevancy", "context_recall", "context_precision"]

os.environ["RAGAS_MAX_WAIT"] = "600"
import ragas.executor as _rex

_rex.DEFAULT_TIMEOUT = 600


def _prompt_to_messages(prompt: PromptValue) -> list[dict[str, str]]:
    """Convert a LangChain PromptValue into OpenAI-style chat messages."""
    role_map = {"system": "system", "human": "user", "ai": "assistant"}
    messages: list[dict[str, str]] = []
    try:
        for msg in prompt.to_messages():
            role = role_map.get(getattr(msg, "type", "human"), "user")
            content = str(getattr(msg, "content", "") or "")
            if content:
                messages.append({"role": role, "content": content})
    except Exception:
        messages = []
    if not messages:
        messages = [{"role": "user", "content": prompt.to_string()}]
    return messages


class FastEmbedRagasEmbeddings(BaseRagasEmbeddings):
    """Zero-PyTorch ONNX FastEmbed embeddings wrapper compatible with RAGAS."""

    def __init__(
        self,
        model_name: str = EMBEDDING_MODEL,
        model: TextEmbedding | None = None,
    ):
        super().__init__()
        self.run_config = RunConfig()
        self.model_name = model_name
        self._model = model or TextEmbedding(model_name=model_name)

    def embed_query(self, text: str) -> list[float]:
        return next(self._model.query_embed(text)).tolist()

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        return [vec.tolist() for vec in self._model.embed(texts)]

    async def aembed_query(self, text: str) -> list[float]:
        return await asyncio.to_thread(self.embed_query, text)

    async def aembed_documents(self, texts: list[str]) -> list[list[float]]:
        return await asyncio.to_thread(self.embed_documents, texts)


@dataclass
class CloudJudgeLLM(BaseRagasLLM):
    """RAGAS judge LLM backed by the dual-provider Gemini/Groq LLMClient."""

    llm_client: LLMClient = field(default_factory=LLMClient)
    fast: bool = False
    max_tokens: int = 2400

    def generate_text(
        self,
        prompt: PromptValue,
        n: int = 1,
        temperature: float = 0.01,
        stop: list[str] | None = None,
        callbacks: Callbacks = None,
    ) -> LLMResult:
        del stop, callbacks
        messages = _prompt_to_messages(prompt)
        temp = self.get_temperature(n) if temperature is None else float(temperature)
        generations: list[Generation] = []
        for _ in range(max(1, n)):
            text = ""
            try:
                text = self.llm_client.complete(
                    messages,
                    fast=self.fast,
                    temperature=temp,
                    max_tokens=self.max_tokens,
                )
            except Exception:
                if not self.fast:
                    raise
            if not text and self.fast:
                text = self.llm_client.complete(
                    messages,
                    fast=False,
                    temperature=temp,
                    max_tokens=self.max_tokens,
                )
            generations.append(Generation(text=text))
        return LLMResult(generations=[generations])

    async def agenerate_text(
        self,
        prompt: PromptValue,
        n: int = 1,
        temperature: float | None = 0.01,
        stop: list[str] | None = None,
        callbacks: Callbacks = None,
    ) -> LLMResult:
        return await asyncio.to_thread(
            self.generate_text,
            prompt,
            n,
            self.get_temperature(n) if temperature is None else temperature,
            stop,
            callbacks,
        )

    def is_finished(self, response: LLMResult) -> bool:
        if not response.generations or not response.generations[0]:
            return False
        return all(bool((g.text or "").strip()) for g in response.generations[0])


def build_judge_llm(judge: str = "gemini") -> tuple[Any, str]:
    """Build the RAGAS judge LLM and return (evaluator_llm, display_label)."""
    if judge == "gemini":
        client = LLMClient()
        if client._gemini and client._groq:
            label = f"Gemini {GEMINI_FAST_MODEL} (Groq {GROQ_FAST_MODEL} fallback)"
        elif client._gemini:
            label = f"Gemini {GEMINI_FAST_MODEL}"
        else:
            label = f"Groq {GROQ_FAST_MODEL}"
        return CloudJudgeLLM(llm_client=client, fast=True), label

    if judge == "groq":
        if not GROQ_API_KEY:
            raise ValueError("GROQ_API_KEY is required when using --judge groq.")
        client = LLMClient(gemini_key="", groq_key=GROQ_API_KEY)
        return CloudJudgeLLM(llm_client=client, fast=False), client.primary_label

    if judge == "ollama":
        from langchain_ollama import ChatOllama
        from ragas.llms import LangchainLLMWrapper

        llm = LangchainLLMWrapper(ChatOllama(model=OLLAMA_JUDGE_MODEL, temperature=0))
        return llm, f"Ollama ({OLLAMA_JUDGE_MODEL})"

    raise ValueError(f"Unsupported judge '{judge}'. Choose from: gemini, groq, ollama.")


def load_eval_data(split: str = "dev") -> pd.DataFrame:
    df = pd.read_csv(EVAL_CSV)
    if split == "dev":
        return df.iloc[:7].reset_index(drop=True)
    if split == "test":
        return df.iloc[7:].reset_index(drop=True)
    return df


def build_ragas_dataset(
    df: pd.DataFrame,
    mode: str,
    use_ollama: bool = False,
    embedder: Embedder | None = None,
) -> Dataset:
    embedder = embedder or Embedder()
    rag = None
    reranker = None

    if mode == "rag":
        rag = RAGChain(
            use_rewriter=not use_ollama,
            use_ollama=use_ollama,
            use_reranker=True,
            embedder=embedder,
        )
    elif mode == "agent":
        if not AGENT_AVAILABLE or run_agent is None:
            raise RuntimeError("Agent mode is unavailable.")
        reranker = Reranker()
    else:
        raise ValueError(f"Unsupported mode '{mode}'. Choose from: rag, agent.")

    questions, answers, contexts, ground_truths = [], [], [], []
    for _, row in df.iterrows():
        q = str(row["question"])
        gt = str(row["ground_truth"])
        log.info("Evaluating [%s]: %s", mode, q[:70])

        if mode == "rag":
            result = rag.answer(q, top_k=TOP_K, return_sources=True)
            ans = result["answer"]
            ctx = [str(c) for c in (result.get("contexts") or []) if str(c).strip()]
        else:
            result = run_agent(q, embedder=embedder, reranker=reranker, top_k=TOP_K)
            ans = result["answer"]
            ctx = [str(c) for c in (result.get("contexts") or []) if str(c).strip()]
            if not ctx:
                ctx = [
                    str(s.get("excerpt", "")).strip()
                    for s in result.get("sources", [])
                    if str(s.get("excerpt", "")).strip()
                ]

        questions.append(q)
        answers.append(ans)
        contexts.append(ctx or ["No relevant context retrieved."])
        ground_truths.append(gt)

    return Dataset.from_dict({
        "question": questions,
        "answer": answers,
        "contexts": contexts,
        "ground_truth": ground_truths,
    })


def run_eval(
    mode: str = "rag",
    split: str = "dev",
    save: bool = False,
    judge: str = "gemini",
    use_ollama: bool = False,
) -> pd.DataFrame:
    df = load_eval_data(split)
    embedder = Embedder()
    dataset = build_ragas_dataset(df, mode=mode, use_ollama=use_ollama, embedder=embedder)

    evaluator_llm, judge_label = build_judge_llm(judge)
    ragas_emb = FastEmbedRagasEmbeddings(model_name=EMBEDDING_MODEL, model=embedder.model)
    max_workers = 1 if judge == "ollama" else 3
    run_config = RunConfig(timeout=600, max_retries=3, max_workers=max_workers, max_wait=120)

    scores = evaluate(
        dataset,
        metrics=[faithfulness, answer_relevancy, context_recall, context_precision],
        llm=evaluator_llm,
        embeddings=ragas_emb,
        raise_exceptions=False,
        run_config=run_config,
    )

    results_df = scores.to_pandas()
    pipeline_label = "ollama" if (mode == "rag" and use_ollama) else "prod"
    print(f"\nRAGAS Results | mode={mode} ({pipeline_label}) | split={split} | judge={judge_label}")
    print("-" * 68)
    for col in METRICS:
        if col in results_df.columns:
            val = results_df[col].mean()
            print(f"  {col:<20}: {val:.3f}" if pd.notna(val) else f"  {col:<20}: N/A")

    if save:
        BENCH_DIR.mkdir(exist_ok=True)
        fname = BENCH_DIR / f"eval_{mode}_{split}_{date.today().isoformat()}.csv"
        results_df.to_csv(fname, index=False)
        log.info("Saved evaluation results to %s", fname)

    return results_df


def main() -> None:
    setup_logging(level="INFO")
    parser = argparse.ArgumentParser(description="Run RAGAS evaluation on RBI Circular RAG.")
    parser.add_argument("--mode", choices=["rag", "agent"], default="rag")
    parser.add_argument("--split", choices=["dev", "test", "all"], default="dev")
    parser.add_argument("--judge", choices=["gemini", "groq", "ollama"], default="gemini")
    parser.add_argument(
        "--ollama",
        action="store_true",
        help="Evaluate local Ollama RAG instead of the cloud production RAG pipeline.",
    )
    parser.add_argument("--save", action="store_true")
    args = parser.parse_args()
    run_eval(
        mode=args.mode,
        split=args.split,
        save=args.save,
        judge=args.judge,
        use_ollama=args.ollama,
    )


if __name__ == "__main__":
    main()
