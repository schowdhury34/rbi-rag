"""Local ONNX cross-encoder reranker via FastEmbed (zero API cost)."""

import logging
import re
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).parent.parent))
from config import RERANKER_MODEL

log = logging.getLogger(__name__)


def _normalize_for_cross_encoder(text: str) -> str:
    """Flatten Markdown table delimiters so MS-MARCO cross-encoders score table rows cleanly."""
    cleaned = re.sub(r"\|[\s\-:]+\|", " ", text)
    cleaned = cleaned.replace("|", " ")
    return re.sub(r"\s+", " ", cleaned).strip()


class Reranker:
    def __init__(self, model_name: str = RERANKER_MODEL):
        self.model_name = model_name
        self._model = None
        try:
            from fastembed.rerank.cross_encoder import TextCrossEncoder

            self._model = TextCrossEncoder(model_name=model_name)
            log.info("Loaded ONNX reranker: %s", model_name)
        except Exception as exc:
            log.warning("Cross-encoder reranker unavailable (%s); falling back to RRF order", exc)

    def rerank(self, query: str, chunks: list[dict], top_k: int = 5) -> list[dict]:
        if not chunks or self._model is None:
            return chunks[:top_k]

        passages = []
        for c in chunks:
            subj = c.get("metadata", {}).get("subject", "")
            text = _normalize_for_cross_encoder(c.get("text", ""))[:1400]
            passages.append(f"{subj}. {text}" if subj else text)

        try:
            scores = [float(s) for s in self._model.rerank(query, passages)]
        except Exception as exc:
            log.warning("Reranking failed: %s", exc)
            return chunks[:top_k]

        # Blend upstream BGE+BM25 RRF rank (55%) with cross-encoder rank (45%)
        ce_order = sorted(range(len(chunks)), key=lambda i: (-scores[i], i))
        ce_rank = {idx: rank for rank, idx in enumerate(ce_order, 1)}

        rescored = []
        for idx, c in enumerate(chunks):
            upstream_rank = idx + 1
            blended = 0.55 / (10 + upstream_rank) + 0.45 / (10 + ce_rank[idx])
            rescored.append({
                **c,
                "rerank_score": scores[idx],
                "score": blended,
            })

        rescored.sort(key=lambda x: x["score"], reverse=True)
        return rescored[:top_k]
