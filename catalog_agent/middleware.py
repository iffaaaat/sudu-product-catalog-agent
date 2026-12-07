"""Middleware that wraps every model call.

StateContextMiddleware  -- dynamic context injection: before each model call,
    append an authoritative summary of agent state (selected product,
    shortlist with ids, ids shown so far) to the system prompt, and when the
    model is about to answer a needs_clarification search result, a hard
    reminder to present exactly those choices and ask nothing else.
    Why: the model then copies ids from current state instead of recalling
    them from a long transcript (write-up q. d, case 4), and the brief's
    "the tool owns the question" rule is enforced on every call, not left
    to the static prompt alone.

UsageMiddleware  -- records latency and token usage per model call, so cost
    and speed are measured rather than assumed.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import ModelRequest
from langchain_core.messages import AIMessage, ToolMessage

logger = logging.getLogger(__name__)

MAX_SEEN_IN_CONTEXT = 15


def _pending_clarification(messages: list) -> dict | None:
    """The needs_clarification payload the model is about to answer, if any."""
    for msg in reversed(messages):
        if not isinstance(msg, ToolMessage):
            break  # only the trailing tool results of the current step count
        if msg.name == "search_products":
            try:
                data = json.loads(msg.content)
            except (TypeError, ValueError):
                continue
            if data.get("status") == "needs_clarification":
                return data
    return None


def state_context(state: dict[str, Any], messages: list) -> str:
    lines = ["## Current state (authoritative, maintained by the app)"]
    sel = state.get("selected_product")
    lines.append(f'Selected product: {sel["id"]} {sel["name"]}' if sel else "Selected product: none")

    shortlist = state.get("shortlist") or []
    if shortlist:
        lines.append("Shortlist:")
        lines += [f'- {i["id"]} {i["name"]} x {i["quantity"]} {i["uom"]}' for i in shortlist]
    else:
        lines.append("Shortlist: empty")

    seen = (state.get("seen_product_ids") or [])[-MAX_SEEN_IN_CONTEXT:]
    lines.append("Product ids shown so far (only these may be added): "
                 + (", ".join(seen) if seen else "none"))

    pending = _pending_clarification(messages)
    if pending:
        options = "; ".join(f'{c["id"]} {c["name"]}' for c in pending["choices"])
        lines += [
            "",
            "## Clarification pending",
            f"search_products returned needs_clarification with {len(pending['choices'])} "
            f"choices. List ALL {len(pending['choices'])}, numbered, in this order: {options}. "
            "Do not drop any. Ask only the tool's question (which one?). Do not ask about "
            "size, brand, quantity or anything else.",
        ]
    return "\n".join(lines)


def render_clarification(pending: dict) -> str:
    lines = [pending.get("question") or "Which one do you mean?"]
    lines += [f'{n}. {c["name"]} ({c["code"]})' for n, c in enumerate(pending["choices"], 1)]
    return "\n".join(lines)


def enforce_clarification(pending: dict | None, response):
    """Hard guard for "the tool owns the question".

    Real runs showed gpt-4o-mini sometimes drops choices it judges less
    relevant, despite the prompt and the injected reminder. If the model's
    reply to a pending clarification is a plain answer (no tool calls) that
    does not mention every choice's code, replace it with the tool's own
    question and the full numbered list.
    """
    if not pending:
        return response
    if isinstance(response, AIMessage):  # handlers may return a bare message
        from langchain.agents.middleware.types import ModelResponse
        response = ModelResponse(result=[response])
    result = list(getattr(response, "result", []) or [])
    for i, msg in enumerate(result):
        if isinstance(msg, AIMessage) and not msg.tool_calls:
            text = msg.content if isinstance(msg.content, str) else str(msg.content)
            missing = [c["code"] for c in pending["choices"] if c["code"] not in text]
            if missing:
                logger.info("clarification guard: reply omitted %s; replaced", missing)
                result[i] = msg.model_copy(update={"content": render_clarification(pending)})
                response.result = result
    return response


class StateContextMiddleware(AgentMiddleware):
    def _inject(self, request: ModelRequest) -> ModelRequest:
        extra = state_context(request.state, request.messages)
        prompt = f"{request.system_prompt or ''}\n\n{extra}".strip()
        return request.override(system_prompt=prompt)

    def wrap_model_call(self, request, handler):
        pending = _pending_clarification(request.messages)
        return enforce_clarification(pending, handler(self._inject(request)))

    async def awrap_model_call(self, request, handler):
        pending = _pending_clarification(request.messages)
        return enforce_clarification(pending, await handler(self._inject(request)))


class UsageMiddleware(AgentMiddleware):
    """Per-call latency and tokens; `records` keeps them for reporting."""

    def __init__(self):
        super().__init__()
        self.records: list[dict[str, Any]] = []

    def _record(self, started: float, response) -> None:
        usage = {}
        for msg in getattr(response, "result", []) or []:
            usage = getattr(msg, "usage_metadata", None) or usage
        rec = {
            "latency_ms": round((time.perf_counter() - started) * 1000),
            "input_tokens": usage.get("input_tokens"),
            "output_tokens": usage.get("output_tokens"),
            "cached_tokens": (usage.get("input_token_details") or {}).get("cache_read"),
        }
        self.records.append(rec)
        logger.info("model call %s", rec)

    def wrap_model_call(self, request, handler):
        started = time.perf_counter()
        response = handler(request)
        self._record(started, response)
        return response

    async def awrap_model_call(self, request, handler):
        started = time.perf_counter()
        response = await handler(request)
        self._record(started, response)
        return response
