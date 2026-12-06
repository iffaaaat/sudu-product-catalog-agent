"""Hybrid product search: keyword lane + semantic lane -> one ranking -> decision.

score = w_sem * semantic + w_kw * keyword
      + exact_bonus   if the whole query equals the product's code or name
      + agree_bonus   if both lanes rank the product in their own top-k

Decision (auto-select only when we are sure AND clearly ahead):
  auto_select          top score >= auto_threshold
                       and (top - second) >= auto_margin
                       and the query is not an exact match for 2+ products
  needs_clarification  top score >= floor            -> top 5 for the user
  no_results           nothing reaches the floor
"""

from __future__ import annotations

import copy
import logging
from dataclasses import asdict, dataclass

import numpy as np

from catalog import CatalogService

from .embeddings import Embedder, EmbeddingUnavailable
from .normalize import compact, norm_text, tokens

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SearchConfig:
    w_sem: float = 0.6
    w_kw: float = 0.4
    exact_bonus: float = 0.3
    agree_bonus: float = 0.1
    agree_k: int = 5
    desc_weight: float = 0.5      # a query word found only in the description
    auto_threshold: float = 0.75
    auto_margin: float = 0.15
    floor: float = 0.30
    max_choices: int = 5
    # Keyword-only fallback (no embeddings): auto-select ONLY on a unique
    # exact code/name match; everything else becomes a clarification.
    fallback_floor: float = 0.34
    # Semantic rescaling. Raw cosine from text-embedding-3-small sits in a
    # narrow band (unrelated products still score ~0.23), while keyword
    # scores use the full 0..1 range, so raw cosine under-weights the
    # semantic lane. Rescale so a typical unrelated product -> 0 and a
    # typical best match -> 1. Constants measured label-free over all
    # 20x63 eval query/product pairs: median pair 0.23, median best 0.68.
    # Only the bottom is clipped, so strong matches keep their order.
    rescale_semantic: bool = True   # adopted: top-1 15->16, auto 7/7 -> 9/9
    sem_low: float = 0.23
    sem_high: float = 0.68


def product_text(row: dict) -> str:
    """What the semantic lane sees for one product."""
    return f'{row["name"]} ({row["code"].strip()}). Category: {row["category"]}. {row["description"]}'


class HybridSearch:
    def __init__(
        self,
        catalog: CatalogService | None = None,
        embedder: Embedder | None = None,
        config: SearchConfig | None = None,
    ):
        catalog = catalog or CatalogService()
        # Deep copy: CatalogService hands out its internal dicts (finding),
        # so we never keep references that our code could mutate.
        self.rows = copy.deepcopy(catalog.all_products())
        self.by_id = {r["id"]: r for r in self.rows}
        self.config = config or SearchConfig()
        self.embedder = embedder if embedder is not None else Embedder()

        self._name_code_tokens = [set(tokens(f'{r["name"]} {r["code"]}')) for r in self.rows]
        self._desc_tokens = [set(tokens(r["description"])) for r in self.rows]
        self._compact_name = [compact(r["name"]) for r in self.rows]
        self._compact_code = [compact(r["code"]) for r in self.rows]

        self._doc_vectors: np.ndarray | None = None
        try:
            self._doc_vectors = self.embedder.embed_documents([product_text(r) for r in self.rows])
        except EmbeddingUnavailable as exc:
            logger.warning("semantic lane disabled, keyword-only: %s", exc)

    # -- lanes ----------------------------------------------------------------

    def keyword_scores(self, query: str) -> tuple[np.ndarray, np.ndarray]:
        """(score in [0,1] per product, exact-match flag per product)."""
        q_tokens = tokens(query)
        q_compact = compact(query)
        n = len(self.rows)
        scores = np.zeros(n, dtype=np.float32)
        exact = np.zeros(n, dtype=bool)
        if not q_compact:
            return scores, exact
        for i in range(n):
            if q_tokens:
                hit = sum(
                    1.0 if t in self._name_code_tokens[i]
                    else self.config.desc_weight if t in self._desc_tokens[i]
                    else 0.0
                    for t in q_tokens
                )
                scores[i] = hit / len(q_tokens)
            # Query written as one squashed word/code: 'wd40', 'cblpvc25'.
            if len(q_compact) >= 4 and (
                q_compact in self._compact_name[i] or q_compact in self._compact_code[i]
            ):
                scores[i] = 1.0
            exact[i] = q_compact in (self._compact_name[i], self._compact_code[i])
        return scores, exact

    def _semantic_scores(self, q_vec: np.ndarray | None) -> np.ndarray | None:
        if q_vec is None or self._doc_vectors is None:
            return None
        # Cosine similarity (vectors are unit length).
        cos = self._doc_vectors @ q_vec
        cfg = self.config
        if cfg.rescale_semantic:
            return np.maximum(0.0, (cos - cfg.sem_low) / (cfg.sem_high - cfg.sem_low))
        return np.clip(cos, 0.0, 1.0)

    # -- combine + decide -----------------------------------------------------

    def score_all(self, query: str, sem: np.ndarray | None) -> tuple[list[dict], str, int]:
        """Every product in final score order, plus lane mode and #exact matches."""
        cfg = self.config
        kw, exact = self.keyword_scores(query)
        mode = "hybrid" if sem is not None else "keyword_only"

        if sem is not None:
            k = cfg.agree_k
            top_kw = {i for i in np.argsort(-kw, kind="stable")[:k] if kw[i] > 0}
            top_sem = set(np.argsort(-sem, kind="stable")[:k])
            agree = np.array([i in top_kw and i in top_sem for i in range(len(self.rows))])
            score = cfg.w_sem * sem + cfg.w_kw * kw + cfg.exact_bonus * exact + cfg.agree_bonus * agree
        else:
            agree = np.zeros(len(self.rows), dtype=bool)
            sem = np.zeros(len(self.rows), dtype=np.float32)
            score = kw + cfg.exact_bonus * exact

        order = sorted(range(len(self.rows)), key=lambda i: (-float(score[i]), self.rows[i]["id"]))
        ranked = [
            {
                "id": self.rows[i]["id"],
                "name": self.rows[i]["name"],
                "code": self.rows[i]["code"].strip(),
                "score": round(float(score[i]), 4),
                "keyword": round(float(kw[i]), 4),
                "semantic": round(float(sem[i]), 4),
                "exact": bool(exact[i]),
                "agree": bool(agree[i]),
            }
            for i in order
        ]
        return ranked, mode, int(exact.sum())

    def _rank(self, query: str, sem: np.ndarray | None) -> dict:
        ranked, mode, n_exact = self.score_all(query, sem)
        return self._decide(query, ranked, mode, n_exact)

    def _decide(self, query: str, ranked: list[dict], mode: str, n_exact: int) -> dict:
        cfg = self.config
        top = ranked[0]
        second = ranked[1]["score"] if len(ranked) > 1 else 0.0
        margin = round(top["score"] - second, 4)
        base = {"query": query, "mode": mode, "margin": margin}

        if mode == "hybrid":
            floor = cfg.floor
            confident = top["score"] >= cfg.auto_threshold and margin >= cfg.auto_margin
        else:
            floor = cfg.fallback_floor
            confident = top["exact"] and n_exact == 1

        if n_exact > 1:
            confident = False
            reason = "exact_match_ambiguous"
        elif confident:
            reason = "exact_unique" if top["exact"] else "high_confidence"
        elif top["score"] < floor:
            reason = "below_floor"
        else:
            reason = "low_margin" if top["score"] >= cfg.auto_threshold else "low_confidence"

        if confident:
            return {**base, "status": "auto_selected", "reason": reason,
                    "confidence": top["score"], "results": [top]}
        choices = [r for r in ranked[: cfg.max_choices] if r["score"] >= floor]
        if not choices:
            # Nothing reached the floor, but the closest rows are still the
            # best "did you mean" suggestions (the scale makes some correct
            # semantic matches land just under the floor -- see EVAL notes).
            return {**base, "status": "no_results", "reason": reason,
                    "confidence": top["score"], "results": [],
                    "suggestions": [r for r in ranked[:3] if r["score"] > 0]}
        return {**base, "status": "needs_clarification", "reason": reason,
                "confidence": top["score"], "results": choices}

    # -- public API -----------------------------------------------------------

    def query_semantic(self, query: str) -> np.ndarray | None:
        """Semantic scores for a query, or None (keyword-only) on any failure."""
        if self._doc_vectors is None or not norm_text(query):
            return None
        try:
            return self._semantic_scores(self.embedder.embed_query(query))
        except EmbeddingUnavailable as exc:
            logger.warning("query embedding failed, keyword-only: %s", exc)
            return None

    def search(self, query: str) -> dict:
        return self._rank(query, self.query_semantic(query))

    async def asearch(self, query: str) -> dict:
        sem = None
        if self._doc_vectors is not None and norm_text(query):
            try:
                sem = self._semantic_scores(await self.embedder.aembed_query(query))
            except EmbeddingUnavailable as exc:
                logger.warning("query embedding failed, keyword-only: %s", exc)
        return self._rank(query, sem)

    def config_dict(self) -> dict:
        return asdict(self.config)
