"""End-to-end smoke test verifying vector index, retrieval, and answer generation."""

import sys
from pathlib import Path

sys.path.append(str(Path(__file__).parent.parent))
from config import TOP_K
from ingest.embedder import Embedder
from retrieval.rag_chain import RAGChain
from utils.logger import setup_logging

setup_logging(level="WARNING")

TEST_QUERIES = [
    "What are the Priority Sector Lending targets for commercial banks?",
    "What are the KYC customer due diligence requirements for banks?",
    "What are the CRR and SLR requirements for commercial banks?",
    "What are the foreign exchange remittance limits under LRS?",
    "What are the RBI guidelines for Prepaid Payment Instruments (PPIs)?",
]


def main() -> None:
    embedder = Embedder()
    count = embedder.count()
    if count == 0:
        print("ERROR: Vector store is empty. Run `python scripts/run_ingestion.py --skip-crawl` first.")
        sys.exit(1)

    print(f"Vector store ready: {count:,} passages across {len(embedder.get_unique_circulars())} circulars")
    rag = RAGChain(use_rewriter=True, use_reranker=True, embedder=embedder)
    print(f"Active LLM: {rag.model_label}\n")

    passed = failed = 0
    for q in TEST_QUERIES:
        try:
            res = rag.answer(q, top_k=TOP_K, return_sources=True)
            ans = res["answer"]
            srcs = res["sources"]
            ok = (
                len(ans) > 60
                and bool(srcs)
                and "could not find this in the indexed circulars" not in ans.lower()
            )
            status = "PASS" if ok else "FAIL"
            if ok:
                passed += 1
            else:
                failed += 1
            print(f"[{status}] {q}")
            print(f"  Answer : {ans[:150].replace(chr(10), ' ')}...")
            if srcs:
                top = srcs[0]
                print(f"  Source : {top.get('circular_no', 'N/A')} ({top.get('date', 'N/A')}) p.{top.get('page', 'N/A')}")
            print()
        except Exception as exc:
            print(f"[FAIL] {q} -> {exc}\n")
            failed += 1

    print(f"Results: {passed} passed, {failed} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
