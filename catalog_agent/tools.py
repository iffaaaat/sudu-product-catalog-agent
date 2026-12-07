"""The agent's four tools.

Every tool returns either a dict or a LangGraph Command, and every result the
model sees is at most 2,000 characters (see `_fit`). Tools that change state
return a Command so the update goes through the state reducers.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from typing import Annotated, Any

from langchain_core.messages import ToolMessage
from langchain_core.tools import InjectedToolCallId, tool
from langgraph.prebuilt import InjectedState
from langgraph.types import Command

from catalog import ProductNotFound

from .services.catalog_client import CatalogClient
from .services.search import HybridSearch

MAX_CHARS = 2000
# Catalog ids are 'P-0001' or legacy 7-digit '0090012' (data finding).
_ID_SHAPE = re.compile(r"(?i)^(p-\d{3,}|\d{7})$")
MAX_QUANTITY = 10_000

# Fields the user decides on and the shortlist needs. Never dropped.
_CORE_FIELDS = ("id", "name", "code", "price", "currency", "uom", "stock")


# -- services (built once, lazily, so importing tools needs no network) -------

@lru_cache(maxsize=1)
def catalog() -> CatalogClient:
    return CatalogClient()


@lru_cache(maxsize=1)
def search_engine() -> HybridSearch:
    return HybridSearch()


# -- helpers ------------------------------------------------------------------

def _fit(payload: dict[str, Any]) -> str:
    """Serialise for the model, guaranteeing <= MAX_CHARS.

    Drop order: description is shortened first (long free text, least useful
    in chat -- only P-0061 needs it), then any other non-core field. Core
    fields (_CORE_FIELDS) are never removed.
    """
    text = json.dumps(payload, ensure_ascii=False)
    if len(text) <= MAX_CHARS:
        return text
    payload = json.loads(text)  # private deep copy
    product = payload.get("product")
    if isinstance(product, dict) and product.get("description"):
        over = len(text) - MAX_CHARS
        desc = product["description"]
        keep = max(0, len(desc) - over - len(" ...[truncated]") - 1)
        product["description"] = desc[:keep].rstrip() + " ...[truncated]"
        product["description_truncated"] = True
        text = json.dumps(payload, ensure_ascii=False)
    if len(text) > MAX_CHARS and isinstance(product, dict):
        for key in [k for k in product if k not in _CORE_FIELDS]:
            del product[key]
            text = json.dumps(payload, ensure_ascii=False)
            if len(text) <= MAX_CHARS:
                break
    if len(text) > MAX_CHARS:  # should be unreachable; never send over budget
        text = json.dumps({"status": "error", "message": "result too large to display"})
    return text


def _command(tool_call_id: str, payload: dict[str, Any], **state_updates: Any) -> Command:
    return Command(update={
        "messages": [ToolMessage(_fit(payload), tool_call_id=tool_call_id)],
        **state_updates,
    })


def _choice(row: dict[str, Any]) -> dict[str, Any]:
    """What one search hit looks like to the model: short, no description."""
    return {"id": row["id"], "name": row["name"], "code": row["code"],
            "confidence": round(row["score"], 3)}


def _product_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "code": row["code"],
        "category": row["category"],
        "price": row["price"],
        "currency": row["currency"],
        "uom": row["uom"],
        "stock": row["stock"],
        "price_note": None if row["price"] is not None else "price on request",
        "stock_note": None if row["stock"] is not None else "stock unknown",
        "description": row["description"],
    }


def _summary(row: dict[str, Any]) -> dict[str, Any]:
    """Compact product for selected_product in state."""
    return {k: row[k] for k in ("id", "name", "code", "price", "currency", "uom", "stock")}


# -- tools --------------------------------------------------------------------

@tool
async def search_products(
    query: str,
    tool_call_id: Annotated[str, InjectedToolCallId],
) -> Command:
    """Find catalog products by name, code or description.

    Returns status "auto_selected" (one confident match, already selected),
    "needs_clarification" (up to 5 choices -- show them and let the user
    pick; do not add your own questions), or "no_results" (with suggestions).
    """
    if not query or not query.strip():
        return _command(tool_call_id, {
            "status": "error", "error": "empty_query",
            "message": "Please tell me what product you are looking for."})

    # A product id typed by the user ('P-0007', ' p-0007 ') is an exact,
    # unambiguous reference: select it directly. Text search would treat
    # 'P-0007' as words and suggest e.g. 'Safety Boots Size 7'.
    pid = catalog().resolve_id(query)
    if pid is not None:
        row = catalog().get_product(pid)
        return _command(tool_call_id, {
            "status": "auto_selected", "query": query, "reason": "product_id",
            "product": {"id": row["id"], "name": row["name"], "code": row["code"],
                        "confidence": 1.0}},
            selected_product=_summary(row), seen_product_ids=[row["id"]])

    # Shaped like an id ('P-9999', '0090099') but not in the catalog: say so,
    # instead of text-searching it into unrelated "closest products".
    if _ID_SHAPE.match(query.strip()):
        return _command(tool_call_id, {
            "status": "no_results", "error": "product_not_found", "query": query,
            "message": f"No product with id {query.strip()!r}. Try a product name or code.",
            "categories": catalog().categories()})

    result = await search_engine().asearch(query)  # awaits network I/O
    mode_note = ("Semantic search unavailable; keyword-only results."
                 if result["mode"] == "keyword_only" else None)

    if result["status"] == "auto_selected":
        row = catalog().get_product(result["results"][0]["id"])
        payload = {"status": "auto_selected", "query": query,
                   "product": _choice(result["results"][0]), "note": mode_note}
        return _command(tool_call_id, payload,
                        selected_product=_summary(row),
                        seen_product_ids=[row["id"]])

    if result["status"] == "needs_clarification":
        choices = [_choice(r) for r in result["results"]]
        payload = {"status": "needs_clarification", "query": query,
                   "question": "Several products match. Which one do you mean?",
                   "choices": choices, "note": mode_note}
        return _command(tool_call_id, payload,
                        seen_product_ids=[c["id"] for c in choices])

    suggestions = [_choice(r) for r in result.get("suggestions", [])]
    payload = {"status": "no_results", "query": query,
               "message": (f'I couldn\'t find a confident match for "{query}". '
                           "Try a product name, code or category."),
               "closest_products": suggestions,
               "categories": catalog().categories(),
               "note": mode_note}
    return _command(tool_call_id, payload,
                    seen_product_ids=[s["id"] for s in suggestions])


@tool
def get_product_details(
    product_id: str,
    tool_call_id: Annotated[str, InjectedToolCallId],
) -> Command:
    """Full detail for one product id: price, stock, description. Also marks it as the selected product."""
    try:
        row = catalog().get_product(product_id)
    except ProductNotFound:
        return _command(tool_call_id, {
            "status": "error", "error": "product_not_found", "product_id": product_id,
            "message": f"No product with id {product_id!r}. Search by name instead."})
    return _command(tool_call_id, {"status": "ok", "product": _product_view(row)},
                    selected_product=_summary(row),
                    seen_product_ids=[row["id"]])


@tool
def add_to_shortlist(
    product_id: str,
    quantity: int,
    state: Annotated[dict, InjectedState],
    tool_call_id: Annotated[str, InjectedToolCallId],
) -> Command:
    """Add a quantity of a product to the shortlist. Same product again sums the quantities.

    Only accepts a product_id that search_products or get_product_details
    returned in this conversation.
    """
    def error(code: str, message: str) -> Command:
        return _command(tool_call_id, {"status": "error", "error": code,
                                       "product_id": product_id, "message": message})

    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
        return error("invalid_quantity",
                     f"Quantity must be a whole number above 0 (got {quantity!r}).")
    if quantity > MAX_QUANTITY:
        return error("invalid_quantity",
                     f"Quantity {quantity} is above the {MAX_QUANTITY} limit; please confirm the amount.")

    canonical = catalog().resolve_id(product_id)
    if canonical is None:
        return error("product_not_found", f"No product with id {product_id!r}.")

    # Hard guard (write-up q. d): the model may only add products this
    # conversation actually showed. A real id it guessed is refused.
    if canonical not in (state.get("seen_product_ids") or []):
        return error("product_not_shown",
                     f"{canonical} has not been shown in this conversation. "
                     "Search for it or view its details first.")

    row = catalog().get_product(canonical)
    item = {"id": row["id"], "name": row["name"], "code": row["code"],
            "unit_price": row["price"], "currency": row["currency"],
            "uom": row["uom"], "quantity": quantity}

    existing = next((i for i in state.get("shortlist") or [] if i["id"] == row["id"]), None)
    new_qty = quantity + (existing["quantity"] if existing else 0)
    warnings = []
    if row["price"] is None:
        warnings.append("price on request: excluded from the running total")
    if row["stock"] is not None and new_qty > row["stock"]:
        warnings.append(f"only {row['stock']} {row['uom']} in stock")
    if row["stock"] is None:
        warnings.append("stock unknown")

    return _command(tool_call_id, {
        "status": "added", "product_id": row["id"], "name": row["name"],
        "added": quantity, "quantity_in_shortlist": new_qty,
        "warnings": warnings or None,
    }, shortlist=[item])


@tool
def get_shortlist(state: Annotated[dict, InjectedState]) -> dict[str, Any]:
    """Show the shortlist with quantities, line totals and a running total. Reads agent state only."""
    items = state.get("shortlist") or []
    lines, total, unpriced = [], 0.0, []
    for i in items:
        line_total = None if i["unit_price"] is None else round(i["unit_price"] * i["quantity"], 2)
        if line_total is None:
            unpriced.append(i["id"])
        else:
            total += line_total
        lines.append({"id": i["id"], "name": i["name"], "quantity": i["quantity"],
                      "uom": i["uom"], "unit_price": i["unit_price"], "line_total": line_total})
    result = {
        "status": "ok",
        "items": lines,
        "item_count": len(lines),
        "total": round(total, 2),
        "currency": items[0]["currency"] if items else "MYR",
        "note": (f"Total excludes {', '.join(unpriced)} (price on request)." if unpriced else None),
    }
    # Same 2,000-char guarantee as every other tool: drop line detail first.
    if len(json.dumps(result)) > MAX_CHARS:
        for line in result["items"]:
            line.pop("unit_price", None)
        if len(json.dumps(result)) > MAX_CHARS:
            result["items"] = result["items"][:10]
            result["note"] = ((result["note"] or "") + " Showing first 10 lines.").strip()
    return result


TOOLS = [search_products, get_product_details, add_to_shortlist, get_shortlist]
