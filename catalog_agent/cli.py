"""Terminal chat with the agent.

    python -m catalog_agent.cli                                 # interactive
    python -m catalog_agent.cli --script demos/01.txt --transcript demos/01.md

A script file has one user message per line (blank lines and lines starting
with '#' are skipped). --transcript writes a Markdown record of the
conversation including every tool call and its result.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import uuid
from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from .agent import build_agent
from .middleware import UsageMiddleware


def _fmt_args(args: dict) -> str:
    return ", ".join(f"{k}={v!r}" for k, v in args.items())


def _render(messages: list) -> list[str]:
    """Markdown lines for the new messages of one turn."""
    out = []
    for m in messages:
        if isinstance(m, HumanMessage):
            out.append(f"**User:** {m.content}\n")
        elif isinstance(m, AIMessage):
            for tc in m.tool_calls:
                out.append(f"> 🔧 `{tc['name']}({_fmt_args(tc['args'])})`\n")
            if m.content:
                out.append(f"**Agent:** {m.content}\n")
        elif isinstance(m, ToolMessage):
            body = m.content
            try:
                body = json.dumps(json.loads(body), ensure_ascii=False)
            except (TypeError, ValueError):
                pass
            if len(body) > 400:
                body = body[:400] + " …"
            out.append(f"> ↩️ `{m.name}` → `{body}`\n")
    return out


async def chat(lines: list[str] | None, transcript: Path | None, show_tools: bool) -> None:
    usage = UsageMiddleware()
    agent = build_agent(usage=usage)
    config = {"configurable": {"thread_id": str(uuid.uuid4())}}
    record: list[str] = []
    seen = 0

    async def turn(text: str) -> None:
        nonlocal seen
        state = await agent.ainvoke({"messages": [HumanMessage(text)]}, config)
        new = state["messages"][seen:]
        seen = len(state["messages"])
        rendered = _render(new)
        record.extend(rendered + ["---\n"])
        for line in rendered:
            if show_tools or line.startswith(("**User", "**Agent")):
                print(line)

    if lines is not None:
        for text in lines:
            await turn(text)
    else:
        print("Product catalog agent. Type 'quit' to exit.\n")
        while True:
            try:
                text = input("you> ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if text.lower() in {"quit", "exit"}:
                break
            if text:
                await turn(text)

    calls = usage.records
    if calls:
        tokens_in = sum(r["input_tokens"] or 0 for r in calls)
        tokens_out = sum(r["output_tokens"] or 0 for r in calls)
        lat = sorted(r["latency_ms"] for r in calls)
        summary = (f"_{len(calls)} model calls · {tokens_in} input / {tokens_out} output tokens · "
                   f"median model latency {lat[len(lat) // 2]} ms_")
        record.append(summary + "\n")
        print(summary)
    if transcript:
        transcript.parent.mkdir(parents=True, exist_ok=True)
        transcript.write_text("\n".join(record), encoding="utf-8")
        print(f"transcript written to {transcript}")


def main() -> None:
    logging.basicConfig(level=logging.WARNING)
    ap = argparse.ArgumentParser()
    ap.add_argument("--script", type=Path, help="file with one user message per line")
    ap.add_argument("--transcript", type=Path, help="write a Markdown transcript here")
    ap.add_argument("--quiet-tools", action="store_true", help="hide tool calls in the terminal")
    args = ap.parse_args()
    lines = None
    if args.script:
        lines = [l.strip() for l in args.script.read_text(encoding="utf-8").splitlines()
                 if l.strip() and not l.lstrip().startswith("#")]
    asyncio.run(chat(lines, args.transcript, show_tools=not args.quiet_tools))


if __name__ == "__main__":
    main()
