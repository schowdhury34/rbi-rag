"""Run RAGAS evaluation and diff scores against the previous saved benchmark."""

import argparse
import logging
import sys
from pathlib import Path

import pandas as pd

sys.path.append(str(Path(__file__).parent.parent))
from eval.ragas_eval import run_eval

BENCH_DIR = Path(__file__).parent.parent / "benchmarks"
METRICS = ["faithfulness", "answer_relevancy", "context_recall", "context_precision"]


def compare_with_last(current_df: pd.DataFrame, mode: str) -> None:
    saved = sorted(BENCH_DIR.glob(f"eval_{mode}_*.csv"))
    if len(saved) < 2:
        print("\nNo previous benchmark found for comparison.")
        return

    prev_df = pd.read_csv(saved[-2])
    print(f"\nBenchmark Comparison | mode={mode}")
    print("-" * 54)
    print(f"{'Metric':<22} {'Previous':>10} {'Current':>10} {'Delta':>10}")
    for m in METRICS:
        if m in prev_df.columns and m in current_df.columns:
            prev = prev_df[m].mean()
            curr = current_df[m].mean()
            delta = curr - prev
            sign = "+" if delta >= 0 else ""
            print(f"{m:<22} {prev:>10.3f} {curr:>10.3f} {sign}{delta:>9.3f}")


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["rag", "agent"], default="rag")
    parser.add_argument("--split", choices=["dev", "test", "all"], default="dev")
    parser.add_argument("--save", action="store_true")
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()

    current_df = run_eval(args.mode, args.split, save=args.save)
    if args.compare:
        compare_with_last(current_df, args.mode)


if __name__ == "__main__":
    main()
