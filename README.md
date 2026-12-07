# Product Catalog Research Agent

A LangChain `create_agent` agent that searches a 63-product catalog with
hybrid (keyword + embedding) search, asks the user to choose when a search is
ambiguous, and builds a shortlist whose quantities merge through a custom
LangGraph reducer.

- **Write-up:** [WRITEUP.md](WRITEUP.md)
- **Demos:** [demos/](demos/README.md), four real `gpt-4o-mini` transcripts
- **Eval:** top-1 **16/20** on `eval/queries.json`, against 10/20 for the built-in keyword search

## Setup

Python 3.10+ (developed on 3.13).

```bash
git clone https://github.com/iffaaaat/sudu-product-catalog-agent.git
cd sudu-product-catalog-agent
python3 -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

The agent and the embedding lane use OpenAI (`gpt-4o-mini` and
`text-embedding-3-small`):

```bash
export OPENAI_API_KEY=sk-...          # Windows PowerShell: $env:OPENAI_API_KEY="sk-..."
```

The chat agent needs a key. The test suite does not (it uses a scripted
model and keyword-only search). If the embedding call fails at runtime,
search falls back to keyword-only instead of erroring.

## Run

```bash
# Chat with the agent
python -m catalog_agent.cli

# Replay a demo script and save its transcript
python -m catalog_agent.cli --script demos/01_ambiguous_search.txt --transcript demos/01_ambiguous_search.md

# Search eval: one PASS/FAIL line per query, plus safety metrics
# (hybrid runs need the key; --baseline and --keyword-only do not)
python -m eval.run_eval --baseline                               # CatalogService.search: 10/20
python -m eval.run_eval --keyword-only                           # our keyword lane: 12/20
python -m eval.run_eval --set rescale_semantic=false --label before   # 15/20
python -m eval.run_eval --label after_rescale                    # 16/20 (current config)

# Tests: 138, no API key or network needed
python -m pytest -q
```

## Layout

```
catalog_agent/
  state.py              AgentState + reducers (add_shortlist_items, seen ids, selected product)
  tools.py              search_products (async), get_product_details, add_to_shortlist, get_shortlist
  agent.py              create_agent wiring + system prompt
  middleware.py         StateContextMiddleware (context injection + clarification guard), UsageMiddleware
  cli.py                terminal chat, script replay, transcripts
  services/
    search.py           hybrid scoring + auto-select / clarify / no-results decision
    embeddings.py       OpenAI embeddings with on-disk cache and keyword-only fallback
    normalize.py        text normalisation (dashes, '6.0mm', squashed codes)
    catalog_client.py   safe wrapper around the third-party CatalogService
catalog/, data/         starter kit, unmodified (verified by hash in tests)
eval/                   queries.json, run_eval.py, results/*.json per run
tests/                  contract tests for CatalogService, normalisation, reducer, tools, agent loop
demos/                  transcripts + the scripts that produced them
```

## Notes for reviewers

- **Starter kit unmodified.** `catalog/` and `data/` are copied from
  `aseriousco/product-catalog-kit` at commit `a9a321d`.
  `tests/test_catalog_contract.py::test_kit_files_are_unmodified` checks their
  SHA-256. The same file documents what I found wrong with `CatalogService`
  and the data.
- **Extra pins in `requirements.txt`.** Pinning only `langchain==1.0.4` and
  `langgraph==1.0.3` fails on a fresh install: pip pulls a newer
  `langgraph-prebuilt` that raises `ImportError: ExecutionInfo`. Its sibling
  packages are pinned to compatible versions. A fresh install from
  `requirements.txt` passes the full test suite.
- **`AgentState` extends LangChain's `AgentState`** instead of a bare
  `TypedDict`, because `create_agent(state_schema=...)` requires it. The
  brief's three fields are unchanged. Two additions:
  - `seen_product_ids` lets `add_to_shortlist` refuse ids the conversation never showed.
  - `selected_product` has a last-write-wins reducer so parallel tool calls (batch) don't conflict.
- **Bonus chosen:** batch operations (demo 04).

## AI assistance

Built with Claude Code as a coding assistant, so each commit lists Claude
as a co-author. I made the design decisions (search approach, the tuning
change, the shortlist guard, the middleware and the bonus) and reviewed each
step.
