import copy

import pytest

from catalog_agent.state import add_shortlist_items, replace_shortlist


def item(pid, qty, **extra):
    return {"id": pid, "name": f"name-{pid}", "unit_price": 1.0, "quantity": qty, **extra}


def qty(shortlist):
    return [(r["id"], r["quantity"]) for r in shortlist]


def test_starts_from_none():
    assert qty(add_shortlist_items(None, [item("P-0001", 2)])) == [("P-0001", 2)]


def test_empty_update_changes_nothing():
    cur = [item("P-0001", 2)]
    assert add_shortlist_items(cur, None) == cur
    assert add_shortlist_items(cur, []) == cur


def test_appends_new_ids_in_order():
    out = add_shortlist_items([item("P-0001", 2)], [item("P-0011", 1)])
    assert qty(out) == [("P-0001", 2), ("P-0011", 1)]


def test_same_id_sums_quantity_and_keeps_position():
    cur = [item("P-0001", 2), item("P-0011", 1)]
    out = add_shortlist_items(cur, [item("P-0001", 3)])
    assert qty(out) == [("P-0001", 5), ("P-0011", 1)]


def test_batch_update_merges_within_itself():
    out = add_shortlist_items(None, [item("A", 5), item("B", 3), item("A", 1)])
    assert qty(out) == [("A", 6), ("B", 3)]


def test_replace_signal_clears():
    assert add_shortlist_items([item("P-0001", 2)], replace_shortlist()) == []


def test_replace_signal_resets_to_new_items():
    out = add_shortlist_items([item("P-0001", 2)], replace_shortlist([item("P-0011", 4)]))
    assert qty(out) == [("P-0011", 4)]


def test_does_not_mutate_inputs():
    cur = [item("P-0001", 2)]
    upd = [item("P-0001", 3)]
    cur_before, upd_before = copy.deepcopy(cur), copy.deepcopy(upd)
    out = add_shortlist_items(cur, upd)
    out[0]["quantity"] = 999
    assert cur == cur_before and upd == upd_before


@pytest.mark.parametrize("bad", [0, -1, 2.5, "3", None, True])
def test_rejects_invalid_quantity(bad):
    with pytest.raises(ValueError):
        add_shortlist_items(None, [item("P-0001", bad)])


def test_rejects_missing_id():
    with pytest.raises(ValueError):
        add_shortlist_items(None, [{"quantity": 1}])


def test_reducer_runs_inside_a_langgraph_graph():
    # Prove LangGraph actually applies OUR reducer to the shortlist channel.
    from langgraph.graph import END, START, StateGraph

    from catalog_agent.state import AgentState

    def add_twice(state):
        return {"shortlist": [item("P-0001", 2), item("P-0001", 3)]}

    def add_other(state):
        return {"shortlist": [item("P-0011", 1)]}

    g = StateGraph(AgentState)
    g.add_node("a", add_twice)
    g.add_node("b", add_other)
    g.add_edge(START, "a")
    g.add_edge("a", "b")
    g.add_edge("b", END)
    out = g.compile().invoke({"messages": [], "shortlist": None})
    assert qty(out["shortlist"]) == [("P-0001", 5), ("P-0011", 1)]


def test_seen_ids_union_keeps_order():
    from catalog_agent.state import add_seen_ids
    assert add_seen_ids(None, ["A", "B"]) == ["A", "B"]
    assert add_seen_ids(["A", "B"], ["B", "C"]) == ["A", "B", "C"]
