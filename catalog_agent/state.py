"""Agent state and the shortlist reducer.

The brief specifies:

    class AgentState(TypedDict):
        messages: Annotated[list, add_messages]
        selected_product: Optional[Dict[str, Any]]
        shortlist: Annotated[Optional[List[Dict]], add_shortlist_items]

create_agent(state_schema=...) requires a subclass of langchain's own
AgentState (which already declares `messages` with add_messages, plus two
private fields the agent loop uses), so we extend that instead of a bare
TypedDict. The three fields are exactly as specified.
"""

from __future__ import annotations

from typing import Annotated, Any, Dict, List, Optional

from langchain.agents import AgentState as _LangChainAgentState

REPLACE_KEY = "__replace__"


def replace_shortlist(items: List[Dict[str, Any]] | None = None) -> Dict[str, Any]:
    """The replace signal: clear the shortlist, then add `items` (default: none)."""
    return {REPLACE_KEY: True, "items": list(items or [])}


def _check_item(item: Dict[str, Any]) -> None:
    # Last line of defence: tools validate first and show the user a friendly
    # error; this guarantees a tool bug can never corrupt the shortlist.
    if not isinstance(item, dict) or not item.get("id"):
        raise ValueError(f"shortlist item needs an 'id': {item!r}")
    qty = item.get("quantity")
    if isinstance(qty, bool) or not isinstance(qty, int) or qty <= 0:
        raise ValueError(f"shortlist quantity must be a positive integer: {qty!r}")


def add_shortlist_items(
    current: Optional[List[Dict[str, Any]]],
    update: Optional[List[Dict[str, Any]] | Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Merge a shortlist update into the current shortlist.

    - new id            -> appended (first-added order is kept)
    - id already there  -> quantities summed, other fields refreshed
    - replace signal    -> {"__replace__": True, "items": [...]} clears the
                           list, then merges `items` into the empty list
    - None / []         -> no change

    Pure: never mutates `current` or `update`; returns new dicts.
    """
    if isinstance(update, dict):
        if not update.get(REPLACE_KEY):
            raise ValueError(f"unexpected shortlist update: {update!r}")
        base: List[Dict[str, Any]] = []
        incoming = update.get("items") or []
    else:
        base = current or []
        incoming = update or []

    for item in incoming:
        _check_item(item)

    merged = [dict(row) for row in base]
    index = {row["id"]: i for i, row in enumerate(merged)}
    for item in incoming:
        i = index.get(item["id"])
        if i is None:
            index[item["id"]] = len(merged)
            merged.append(dict(item))
        else:
            total = merged[i]["quantity"] + item["quantity"]
            merged[i] = {**merged[i], **item, "quantity": total}
    return merged


class AgentState(_LangChainAgentState):
    selected_product: Optional[Dict[str, Any]]
    shortlist: Annotated[Optional[List[Dict[str, Any]]], add_shortlist_items]
