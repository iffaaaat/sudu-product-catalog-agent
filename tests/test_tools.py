"""Tool behaviour, offline: the search engine runs keyword-only here so the
suite needs no API key. (eval/run_eval.py covers the hybrid ranking.)"""

import asyncio
import inspect
import json

import pytest

from catalog import CatalogService
from catalog_agent import tools
from catalog_agent.services.embeddings import Embedder, EmbeddingUnavailable
from catalog_agent.services.search import HybridSearch
from catalog_agent.state import add_shortlist_items


class _Offline(Embedder):
    def _clients(self):
        raise EmbeddingUnavailable("offline test")


@pytest.fixture(autouse=True)
def offline_search(monkeypatch):
    engine = HybridSearch(embedder=_Offline())
    monkeypatch.setattr(tools, "search_engine", lambda: engine)


def call(tool, args, tool_id="call-1"):
    """Invoke a tool the way the agent's ToolNode does (as a tool call)."""
    tc = {"type": "tool_call", "id": tool_id, "name": tool.name, "args": args}
    if inspect.iscoroutinefunction(tool.coroutine):
        return asyncio.run(tool.ainvoke(tc))
    return tool.invoke(tc)


def payload(cmd):
    """(parsed tool message, state update) from a Command result."""
    update = cmd.update
    msg = update["messages"][0]
    return json.loads(msg.content), update


def state(shortlist=None, seen=None):
    return {"messages": [], "shortlist": shortlist, "seen_product_ids": seen or []}


# -- search_products ----------------------------------------------------------

def test_search_is_genuinely_async():
    assert inspect.iscoroutinefunction(tools.search_products.coroutine)


def test_search_auto_selects_unique_exact_code():
    data, update = payload(call(tools.search_products, {"query": "FST-HB-M12X50"}))
    assert data["status"] == "auto_selected"
    assert update["selected_product"]["id"] == "P-0001"
    assert update["seen_product_ids"] == ["P-0001"]


def test_search_ambiguous_returns_at_most_five_choices():
    data, update = payload(call(tools.search_products, {"query": "cable gland pg16"}))
    assert data["status"] == "needs_clarification"
    assert 2 <= len(data["choices"]) <= 5
    assert {"P-0017", "P-0018"} <= {c["id"] for c in data["choices"]}
    assert "selected_product" not in update          # nothing chosen yet
    assert update["seen_product_ids"] == [c["id"] for c in data["choices"]]


def test_search_exact_match_on_two_products_never_auto_selects():
    data, _ = payload(call(tools.search_products, {"query": "TORQMAX"}))
    assert data["status"] == "needs_clarification"


def test_search_no_results_is_friendly_with_alternatives():
    data, _ = payload(call(tools.search_products, {"query": "zzqx flux capacitor"}))
    assert data["status"] == "no_results"
    assert "categories" in data and "Electricals" not in data["categories"]


def test_search_empty_query_is_an_error_not_a_crash():
    data, _ = payload(call(tools.search_products, {"query": "   "}))
    assert data["error"] == "empty_query"


# -- get_product_details ------------------------------------------------------

def test_details_ok_and_selects():
    data, update = payload(call(tools.get_product_details, {"product_id": "P-0011"}))
    assert data["product"]["code"] == "CBL-PVC-25"     # trailing space stripped
    assert update["selected_product"]["id"] == "P-0011"


def test_details_forgiving_id():
    data, _ = payload(call(tools.get_product_details, {"product_id": " p-0011 "}))
    assert data["product"]["id"] == "P-0011"


def test_details_unknown_id():
    data, update = payload(call(tools.get_product_details, {"product_id": "P-9999"}))
    assert data["error"] == "product_not_found"
    assert "selected_product" not in update


def test_details_null_price_is_explained():
    data, _ = payload(call(tools.get_product_details, {"product_id": "P-0053"}))
    assert data["product"]["price"] is None
    assert data["product"]["price_note"] == "price on request"


def test_details_does_not_corrupt_catalog():
    data, _ = payload(call(tools.get_product_details, {"product_id": "P-0001"}))
    tools.catalog().get_product("P-0001")["price"] = -1   # mutate our copy
    assert CatalogService().get_product("P-0001")["price"] != -1


# -- 2,000-character budget ---------------------------------------------------

@pytest.mark.parametrize("pid", [r["id"] for r in CatalogService().all_products()])
def test_every_product_detail_fits_budget(pid):
    cmd = call(tools.get_product_details, {"product_id": pid})
    assert len(cmd.update["messages"][0].content) <= tools.MAX_CHARS


def test_long_row_keeps_core_fields_and_flags_truncation():
    data, _ = payload(call(tools.get_product_details, {"product_id": "P-0061"}))
    p = data["product"]
    assert p["description_truncated"] is True
    for field in ("id", "name", "code", "price", "currency", "uom", "stock"):
        assert field in p


def test_search_results_fit_budget():
    for q in json.load(open("eval/queries.json")):
        cmd = call(tools.search_products, {"query": q["query"]})
        assert len(cmd.update["messages"][0].content) <= tools.MAX_CHARS


# -- add_to_shortlist ---------------------------------------------------------

@pytest.mark.parametrize("bad", [0, -3, 10_001])
def test_add_rejects_invalid_quantity(bad):
    data, update = payload(call(tools.add_to_shortlist, {
        "product_id": "P-0001", "quantity": bad, "state": state(seen=["P-0001"])}))
    assert data["error"] == "invalid_quantity"
    assert "shortlist" not in update


def test_add_rejects_unknown_id():
    data, _ = payload(call(tools.add_to_shortlist, {
        "product_id": "P-9999", "quantity": 1, "state": state()}))
    assert data["error"] == "product_not_found"


def test_add_refuses_real_id_never_shown():
    # The hole from write-up question (d): P-0007 exists, but no tool showed it.
    data, update = payload(call(tools.add_to_shortlist, {
        "product_id": "P-0007", "quantity": 5, "state": state(seen=["P-0001"])}))
    assert data["error"] == "product_not_shown"
    assert "shortlist" not in update


def test_add_shown_id_goes_through_reducer():
    cur = [{"id": "P-0001", "name": "x", "code": "x", "unit_price": 0.85,
            "currency": "MYR", "uom": "PCS", "quantity": 2}]
    data, update = payload(call(tools.add_to_shortlist, {
        "product_id": "P-0001", "quantity": 3, "state": state(cur, ["P-0001"])}))
    assert data["quantity_in_shortlist"] == 5
    merged = add_shortlist_items(cur, update["shortlist"])
    assert [(i["id"], i["quantity"]) for i in merged] == [("P-0001", 5)]


def test_add_warns_on_missing_price():
    data, _ = payload(call(tools.add_to_shortlist, {
        "product_id": "P-0053", "quantity": 1, "state": state(seen=["P-0053"])}))
    assert any("price on request" in w for w in data["warnings"])


# -- get_shortlist ------------------------------------------------------------

def test_shortlist_reads_state_and_totals():
    items = [
        {"id": "P-0001", "name": "Hex Bolt", "code": "a", "unit_price": 0.85,
         "currency": "MYR", "uom": "PCS", "quantity": 10},
        {"id": "P-0053", "name": "Boots", "code": "b", "unit_price": None,
         "currency": "MYR", "uom": "PRS", "quantity": 1},
    ]
    out = call(tools.get_shortlist, {"state": state(items)})
    data = json.loads(out.content)
    assert data["total"] == 8.5
    assert data["items"][1]["line_total"] is None
    assert "P-0053" in data["note"]


def test_shortlist_empty():
    data = json.loads(call(tools.get_shortlist, {"state": state()}).content)
    assert data["items"] == [] and data["total"] == 0


def test_search_by_product_id_selects_it():
    data, update = payload(call(tools.search_products, {"query": " p-0007 "}))
    assert data["status"] == "auto_selected" and data["reason"] == "product_id"
    assert update["selected_product"]["id"] == "P-0007"
    assert update["seen_product_ids"] == ["P-0007"]


def test_search_unknown_id_shape_says_not_found():
    data, update = payload(call(tools.search_products, {"query": "P-9999"}))
    assert data["error"] == "product_not_found"
    assert "closest_products" not in data
    assert "selected_product" not in update
