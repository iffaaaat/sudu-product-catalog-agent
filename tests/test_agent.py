"""End-to-end agent loop with a scripted fake model (no API key).

The fake model replays a fixed list of AI messages (tool calls / replies)
and records the system prompt of every call, so we can check what the
middleware injected. Tools, reducer, checkpointer and middleware are real.
"""

import asyncio
import json

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from catalog_agent import tools
from catalog_agent.agent import build_agent
from catalog_agent.middleware import UsageMiddleware
from catalog_agent.services.embeddings import Embedder, EmbeddingUnavailable
from catalog_agent.services.search import HybridSearch


class _Offline(Embedder):
    def _clients(self):
        raise EmbeddingUnavailable("offline test")


@pytest.fixture(autouse=True)
def offline_search(monkeypatch):
    engine = HybridSearch(embedder=_Offline())
    monkeypatch.setattr(tools, "search_engine", lambda: engine)


class ScriptedModel(GenericFakeChatModel):
    prompts: list = []

    def bind_tools(self, *args, **kwargs):
        return self

    def _generate(self, messages, *args, **kwargs):
        system = [m.content for m in messages if isinstance(m, SystemMessage)]
        self.prompts.append(system[0] if system else "")
        return super()._generate(messages, *args, **kwargs)


def tc(name, n, **args):
    return AIMessage("", tool_calls=[{"id": f"c{n}", "name": name, "args": args}])


def run_turns(script, user_turns):
    model = ScriptedModel(messages=iter(script))
    model.prompts = []
    usage = UsageMiddleware()
    agent = build_agent(model=model, usage=usage)
    config = {"configurable": {"thread_id": "t1"}}

    async def go():
        state = None
        for text in user_turns:
            state = await agent.ainvoke({"messages": [HumanMessage(text)]}, config)
        return state

    return asyncio.run(go()), model, usage


def tool_results(state, name):
    return [json.loads(m.content) for m in state["messages"]
            if isinstance(m, ToolMessage) and m.name == name]


def test_state_persists_across_turns_and_quantities_merge():
    script = [
        tc("search_products", 1, query="FST-HB-M12X50"),
        tc("add_to_shortlist", 2, product_id="P-0001", quantity=2),
        AIMessage("Added 2."),
        tc("add_to_shortlist", 3, product_id="P-0001", quantity=3),
        tc("get_shortlist", 4),
        AIMessage("You have 5."),
    ]
    state, _, _ = run_turns(script, ["add 2 FST-HB-M12X50", "add 3 more and show my list"])
    assert [(i["id"], i["quantity"]) for i in state["shortlist"]] == [("P-0001", 5)]
    assert tool_results(state, "get_shortlist")[-1]["items"][0]["quantity"] == 5


def test_clarification_flow_and_injected_reminder():
    script = [
        tc("search_products", 1, query="cable gland pg16"),
        AIMessage("1. Cable Gland PG16 (CBL-GLD-PG16)\n2. Cable Gland PG16 (CBL-GLD-PG16-BR)\nWhich one?"),
        tc("get_product_details", 2, product_id="P-0018"),
        AIMessage("Brass gland, MYR 1.55."),
    ]
    state, model, _ = run_turns(script, ["cable gland pg16", "the brass one"])
    assert tool_results(state, "search_products")[0]["status"] == "needs_clarification"
    # The model call that answers the search result got the hard reminder...
    assert "Clarification pending" in model.prompts[1]
    assert "P-0018" in model.prompts[1]
    # ...and the next turn's call did not (the clarification was answered).
    assert "Clarification pending" not in model.prompts[2]
    assert state["selected_product"]["id"] == "P-0018"


def test_injected_context_shows_live_shortlist():
    script = [
        tc("search_products", 1, query="FST-HB-M12X50"),
        tc("add_to_shortlist", 2, product_id="P-0001", quantity=4),
        AIMessage("Added."),
        AIMessage("Anything else?"),
    ]
    _, model, _ = run_turns(script, ["add 4 FST-HB-M12X50", "thanks"])
    assert "P-0001 Hex Bolt M12 x 50mm x 4 PCS" in model.prompts[-1]


def test_agent_cannot_add_an_id_it_never_showed():
    script = [
        tc("add_to_shortlist", 1, product_id="P-0007", quantity=5),
        AIMessage("I need to search for it first."),
    ]
    state, _, _ = run_turns(script, ["add 5 anchor bolts"])
    assert tool_results(state, "add_to_shortlist")[0]["error"] == "product_not_shown"
    assert not state.get("shortlist")


def test_usage_middleware_records_every_model_call():
    script = [tc("get_shortlist", 1), AIMessage("Empty.")]
    _, _, usage = run_turns(script, ["show my list"])
    assert len(usage.records) == 2
    assert all(r["latency_ms"] >= 0 for r in usage.records)


def test_batch_parallel_tool_calls_in_one_turn():
    # Bonus: "add 5 of A and 3 of B" -> the model issues parallel calls in one
    # step. Before the selected_product reducer this raised InvalidUpdateError.
    both_searches = AIMessage("", tool_calls=[
        {"id": "s1", "name": "search_products", "args": {"query": "FST-HB-M12X50"}},
        {"id": "s2", "name": "search_products", "args": {"query": "CBL-PVC-25"}},
    ])
    both_adds = AIMessage("", tool_calls=[
        {"id": "a1", "name": "add_to_shortlist", "args": {"product_id": "P-0001", "quantity": 5}},
        {"id": "a2", "name": "add_to_shortlist", "args": {"product_id": "P-0011", "quantity": 3}},
    ])
    more_adds = AIMessage("", tool_calls=[
        {"id": "a3", "name": "add_to_shortlist", "args": {"product_id": "P-0001", "quantity": 2}},
        {"id": "a4", "name": "add_to_shortlist", "args": {"product_id": "P-0011", "quantity": 4}},
    ])
    script = [both_searches, both_adds, AIMessage("Added."), more_adds, AIMessage("Added more.")]
    state, _, _ = run_turns(script, ["add 5 of FST-HB-M12X50 and 3 of CBL-PVC-25",
                                     "add 2 more and 4 more"])
    assert [(i["id"], i["quantity"]) for i in state["shortlist"]] == [("P-0001", 7), ("P-0011", 7)]


def test_clarification_guard_restores_dropped_choices():
    # The model lists only 2 of the 5 choices (seen in real gpt-4o-mini runs);
    # the middleware replaces the reply with the tool's full list.
    script = [
        tc("search_products", 1, query="hex bolt"),   # 5 choices offline
        AIMessage("1. Hex Bolt M12 x 50mm (FST-HB-M12X50)\n2. Hex Bolt M12 x 50mm HD (FST-HB-M12X50-HD)"),
    ]
    state, _, _ = run_turns(script, ["hex bolt"])
    choices = tool_results(state, "search_products")[0]["choices"]
    assert len(choices) == 5
    reply = state["messages"][-1].content
    assert all(c["code"] in reply for c in choices)
    assert reply.startswith("Several products match")


def test_clarification_guard_leaves_complete_reply_alone():
    script = [tc("search_products", 1, query="cable gland pg16")]
    state0, _, _ = run_turns(script + [AIMessage("placeholder")], ["cable gland pg16"])
    choices = tool_results(state0, "search_products")[0]["choices"]
    full = "Pick one:\n" + "\n".join(f'- {c["name"]} [{c["code"]}]' for c in choices)
    state, _, _ = run_turns(script + [AIMessage(full)], ["cable gland pg16"])
    assert state["messages"][-1].content == full
