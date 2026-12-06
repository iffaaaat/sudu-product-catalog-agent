"""Top-1 accuracy of search_products' ranking on eval/queries.json.

    python -m eval.run_eval                       # current config (hybrid)
    python -m eval.run_eval --set rescale_semantic=false --label before
    python -m eval.run_eval --set w_sem=0.4 w_kw=0.6 --label tuned
    python -m eval.run_eval --keyword-only        # semantic lane off
    python -m eval.run_eval --baseline            # CatalogService.search

Prints one line per query (PASS/FAIL, expected rank, decision) and the names
of failing queries, and writes eval/results/<label>.json so two runs can be
compared query by query (see eval/compare.py).
"""

from __future__ import annotations

import argparse
import json
import logging
from dataclasses import replace
from pathlib import Path

from catalog import CatalogService
from catalog_agent.services.embeddings import Embedder
from catalog_agent.services.search import HybridSearch, SearchConfig

HERE = Path(__file__).resolve().parent


class _NoEmbedder(Embedder):
    def _clients(self):
        from catalog_agent.services.embeddings import EmbeddingUnavailable
        raise EmbeddingUnavailable("disabled by --keyword-only")


def _parse_overrides(pairs: list[str]) -> dict:
    out = {}
    for pair in pairs:
        key, value = pair.split("=", 1)
        default = getattr(SearchConfig(), key)
        if isinstance(default, bool):
            out[key] = value.lower() in ("1", "true", "yes")
        else:
            out[key] = type(default)(value)
    return out


def run(label: str, overrides: dict, keyword_only: bool, baseline: bool) -> dict:
    queries = json.loads((HERE / "queries.json").read_text())
    rows = []
    if baseline:
        svc = CatalogService()
        for q in queries:
            ids = [r["id"] for r in svc.search(q["query"], limit=63)]
            rank = ids.index(q["expected_id"]) + 1 if q["expected_id"] in ids else None
            rows.append({**q, "top1": ids[0] if ids else None, "rank": rank,
                         "status": "-", "confidence": None, "margin": None})
    else:
        config = replace(SearchConfig(), **overrides)
        engine = HybridSearch(config=config, embedder=_NoEmbedder() if keyword_only else None)
        for q in queries:
            sem = engine.query_semantic(q["query"])
            out = engine._rank(q["query"], sem)
            ranked = [r["id"] for r in engine.score_all(q["query"], sem)[0]]
            rank = ranked.index(q["expected_id"]) + 1 if q["expected_id"] in ranked else None
            rows.append({**q, "top1": ranked[0], "rank": rank, "status": out["status"],
                         "confidence": out["confidence"], "margin": out["margin"],
                         "reason": out["reason"]})

    correct = sum(r["rank"] == 1 for r in rows)
    auto = [r for r in rows if r["status"] == "auto_selected"]
    result = {"label": label, "overrides": overrides, "keyword_only": keyword_only,
              "baseline": baseline, "top1": correct, "total": len(rows),
              # Safety metrics: a wrong auto-select is the expensive mistake.
              "auto_selected": len(auto),
              "auto_correct": sum(r["rank"] == 1 for r in auto),
              "clarify_contains_expected": sum(
                  r["status"] == "needs_clarification" and r["rank"] is not None
                  and r["rank"] <= 5 for r in rows),
              "right_but_no_results": sum(
                  r["status"] == "no_results" and r["rank"] == 1 for r in rows),
              "rows": rows}
    out_dir = HERE / "results"
    out_dir.mkdir(exist_ok=True)
    (out_dir / f"{label}.json").write_text(json.dumps(result, indent=2))
    return result


def print_report(result: dict) -> None:
    print(f'\n== {result["label"]} ==  top-1: {result["top1"]}/{result["total"]}')
    print(f'{"":4} {"query":34} {"expected":9} {"top1":9} {"rank":>4}  {"decision":20} {"conf":>6} {"margin":>6}')
    for r in result["rows"]:
        mark = "PASS" if r["rank"] == 1 else "FAIL"
        conf = "" if r["confidence"] is None else f'{r["confidence"]:.3f}'
        marg = "" if r["margin"] is None else f'{r["margin"]:.3f}'
        print(f'{mark} {r["query"][:34]:34} {r["expected_id"]:9} {str(r["top1"]):9} '
              f'{str(r["rank"] or "-"):>4}  {r["status"]:20} {conf:>6} {marg:>6}')
    fails = [r["query"] for r in result["rows"] if r["rank"] != 1]
    print(f"\nfailing ({len(fails)}): " + "; ".join(fails))
    if not result["baseline"]:
        a, c = result["auto_selected"], result["auto_correct"]
        print(f"auto-select precision: {c}/{a} correct"
              + ("" if a == c else "   <-- WRONG AUTO-SELECT"))
        print(f'clarifications that contain the expected product: {result["clarify_contains_expected"]}')
        print(f'ranked #1 but status no_results: {result["right_but_no_results"]}')


def main() -> None:
    logging.basicConfig(level=logging.WARNING)
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", default=None)
    ap.add_argument("--set", nargs="*", default=[], metavar="KEY=VALUE")
    ap.add_argument("--keyword-only", action="store_true")
    ap.add_argument("--baseline", action="store_true")
    args = ap.parse_args()
    label = args.label or ("baseline" if args.baseline else
                           "keyword_only" if args.keyword_only else "hybrid")
    print_report(run(label, _parse_overrides(args.set), args.keyword_only, args.baseline))


if __name__ == "__main__":
    main()
