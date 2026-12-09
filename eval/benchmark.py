"""Run RAGAS evaluation and diff scores against the previous saved benchmark."""

import argparse
import sys
from pathlib import Path

import pandas as pd

sys.path.append(str(Path(__file__).parent.parent))
from eval.ragas_eval import METRICS, run_eval
from utils.logger import setup_logging

BENCH_DIR = Path(__file__).parent.parent / "benchmarks"


def _find_previous_benchmark(mode: str, split: str, saved_current: bool) -> Path | None:
    candidates = [
        p
        for p in sorted(BENCH_DIR.glob(f"eval_{mode}_{split}_*.csv"))
        if "copy" not in p.name.lower()
    ]
    if not candidates:
        candidates = [
            p
            for p in sorted(BENCH_DIR.glob(f"eval_{mode}_*.csv"))
            if "copy" not in p.name.lower()
        ]
    min_needed = 2 if saved_current else 1
    if len(candidates) < min_needed:
        return None
    return candidates[-2] if saved_current else candidates[-1]


def compare_with_last(
    current_df: pd.DataFrame,
    mode: str,
    split: str = "dev",
    saved_current: bool = True,
) -> None:
    prev_path = _find_previous_benchmark(mode, split, saved_current=saved_current)
    if prev_path is None:
        print("\nNo previous benchmark found for comparison.")
        return

    prev_df = pd.read_csv(prev_path)
    print(f"\nBenchmark Comparison | mode={mode} | split={split} | vs {prev_path.name}")
    print("-" * 54)
    print(f"{'Metric':<22} {'Previous':>10} {'Current':>10} {'Delta':>10}")
    for m in METRICS:
        if m in prev_df.columns and m in current_df.columns:
            prev = prev_df[m].mean()
            curr = current_df[m].mean()
            if pd.isna(prev) or pd.isna(curr):
                print(f"{m:<22} {'N/A' if pd.isna(prev) else f'{prev:.3f}':>10} {'N/A' if pd.isna(curr) else f'{curr:.3f}':>10} {'N/A':>10}")
                continue
            delta = curr - prev
            sign = "+" if delta >= 0 else ""
            print(f"{m:<22} {prev:>10.3f} {curr:>10.3f} {sign}{delta:>9.3f}")


def main() -> None:
    setup_logging(level="INFO")
    parser = argparse.ArgumentParser(description="Run RAGAS evaluation and compare with previous benchmark.")
    parser.add_argument("--mode", choices=["rag", "agent"], default="rag")
    parser.add_argument("--split", choices=["dev", "test", "all"], default="dev")
    parser.add_argument("--judge", choices=["gemini", "groq", "ollama"], default="gemini")
    parser.add_argument(
        "--ollama",
        action="store_true",
        help="Evaluate local Ollama RAG instead of the cloud production RAG pipeline.",
    )
    parser.add_argument("--save", action="store_true")
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()

    current_df = run_eval(
        mode=args.mode,
        split=args.split,
        save=args.save,
        judge=args.judge,
        use_ollama=args.ollama,
    )
    if args.compare:
        compare_with_last(current_df, args.mode, split=args.split, saved_current=args.save)


if __name__ == "__main__":
    main()
