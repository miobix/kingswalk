"""Agent: a LangGraph tool loop over the MCP tools that triages one alarm and ends with fault, records and unit."""

import argparse
import asyncio
import json
import re
import sys
import time

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import StructuredTool
from langchain_openai import ChatOpenAI
from langgraph.errors import GraphRecursionError
from langgraph.graph import START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition
from mcp import Client, StdioServerParameters
from openai import APIStatusError

from kingswalk import query, tools

LLM_BASE = "http://127.0.0.1:8021/v1"
MAX_TOOL_CALLS = 6
THINKING_BUDGET = 256
UNIT_KINDS = ("equipment", "connector", "inline")
UNITS = [n["id"] for n in json.loads(query.GRAPH_FILE.read_text(encoding="utf-8"))["nodes"] if n.get("kind") in UNIT_KINDS]
CLOSING = ("Name every alarm, record and graph node you rely on by its id. End with exactly these three lines:\n"
           "Fault: <the Tennessee Eastman IDV number 1-20, or 0 if you cannot tell>\n"
           "Records: <the alarm response record ids that apply, best first, separated by commas>\n"
           "Unit: <the graph node id of the equipment or valve where the fault starts>\n"
           f"Unit must be one of {', '.join(UNITS)}; never a sensor XMEAS(n) or a controller CTRLn.")
SYSTEM = (f"You triage alarms on a Tennessee Eastman plant using the tools. {tools.INSTRUCTIONS} You may make at most "
          f"{MAX_TOOL_CALLS} tool calls; call a tool only when its result could change your answer. {CLOSING}")
REPEAT = "You already made this exact call; its result is above."
SPENT = f"Tool budget spent ({MAX_TOOL_CALLS} calls). Answer now from the results above."
RECORD = re.compile(r"ARR-[A-Z]+\(\d+\)-(?:HI|LO)")


def chat_model(url: str = LLM_BASE, thinking_budget: int = THINKING_BUDGET, max_tokens: int = 1024) -> ChatOpenAI:
    return ChatOpenAI(base_url=url, api_key="none", model="llm", temperature=0, max_tokens=max_tokens, timeout=300,
                      extra_body={"chat_template_kwargs": {"enable_thinking": thinking_budget > 0},
                                  "thinking_token_budget": thinking_budget})


def bridge(client: Client, specs, calls: list[dict]) -> list[StructuredTool]:
    """The MCP tools as LangChain tools for one alarm: compact JSON out, tool errors returned as text, a repeated
    identical call answered with REPEAT and every call past the cap with SPENT instead of being run."""
    seen = set()

    def make(spec):
        async def call(**args):
            entry = {"tool": spec.name, "args": args}
            calls.append(entry)
            key = (spec.name, json.dumps(args, sort_keys=True))
            if len(calls) > MAX_TOOL_CALLS:
                entry["result"] = SPENT
            elif key in seen:
                entry["result"] = REPEAT
            else:
                seen.add(key)
                r = await client.call_tool(spec.name, args)
                data = r.structured_content
                if r.is_error:
                    entry["result"] = r.content[0].text if r.content else "tool error"
                else:
                    entry["result"] = json.dumps(data["result"] if set(data) == {"result"} else data,
                                                 separators=(",", ":"))
            return entry["result"]

        return StructuredTool(name=spec.name, description=spec.description or "", args_schema=spec.input_schema,
                              coroutine=call)

    return [make(s) for s in specs]


def build(model, tool_list, steps: list[dict]):
    bound = model.bind_tools(tool_list)

    async def agent(state: MessagesState):
        msg = await bound.ainvoke(state["messages"])
        u = msg.usage_metadata or {}
        steps.append({"prompt_tokens": u.get("input_tokens"), "completion_tokens": u.get("output_tokens"),
                      "tool_calls": [c["name"] for c in msg.tool_calls]})
        return {"messages": [msg]}

    g = StateGraph(MessagesState)
    g.add_node("agent", agent)
    g.add_node("tools", ToolNode(tool_list))
    g.add_edge(START, "agent")
    g.add_conditional_edges("agent", tools_condition)
    g.add_edge("tools", "agent")
    return g.compile()


def parse(text: str) -> dict:
    """The three closing lines; a missing or malformed line gives None (fault 0 is the model saying it cannot tell)."""
    lines = {k.lower(): v.strip(" *`.") for k, v in re.findall(r"^\W*(Fault|Records|Unit)\W*:(.*)$", text, re.M | re.I)}
    fault = re.search(r"\d+", lines.get("fault", ""))
    return {"fault": int(fault[0]) if fault and int(fault[0]) <= 20 else None,
            "records": RECORD.findall(lines.get("records", "")),
            "unit": (lines.get("unit", "").split() or [None])[0]}


async def answer(client: Client, specs, model, alarm_id: str) -> dict:
    """One alarm; the step cap or a rejected request is a scored non-answer, not a crash."""
    calls, steps, text, status = [], [], "", "final"
    start = time.perf_counter()
    try:
        out = await build(model, bridge(client, specs, calls), steps).ainvoke(
            {"messages": [SystemMessage(SYSTEM), HumanMessage(f"Alarm {alarm_id} was raised. Triage it.")]},
            {"recursion_limit": 2 * (MAX_TOOL_CALLS + 2) + 1})
        text = out["messages"][-1].content or ""
    except GraphRecursionError:
        status = "step cap"
    except APIStatusError as e:
        status = f"rejected: {str(e)[:120]}"
    return {"alarm_id": alarm_id, **parse(text), "text": text, "status": status, "tool_calls": calls, "steps": steps,
            "max_prompt_tokens": max((s["prompt_tokens"] or 0 for s in steps), default=0),
            "seconds": round(time.perf_counter() - start, 2)}


async def run(alarm_ids: list[str], model, server) -> list[dict]:
    out = []
    async with Client(server, read_timeout_seconds=300) as client:
        specs = (await client.list_tools()).tools
        start = time.perf_counter()
        for i, a in enumerate(alarm_ids, 1):
            out.append(await answer(client, specs, model, a))
            progress(i, len(alarm_ids), start)
    return out


def progress(i: int, n: int, start: float) -> None:
    """One stderr line at each tenth of the items: done/total, elapsed, ETA."""
    if i == n or i % max(1, n // 10) == 0:
        el = time.perf_counter() - start
        print(f"{i}/{n} elapsed {el / 60:.1f} min, eta {el / i * (n - i) / 60:.1f} min", file=sys.stderr, flush=True)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="python -m kingswalk.agent")
    ap.add_argument("alarm_ids", nargs="+")
    ap.add_argument("--url", default=LLM_BASE)
    ap.add_argument("--thinking-budget", type=int, default=THINKING_BUDGET, help="0 turns thinking off")
    ap.add_argument("--tools-url", help="the tools server's MCP endpoint, e.g. http://tools:8022/mcp; default: stdio")
    args = ap.parse_args(argv)
    server = args.tools_url or StdioServerParameters(command=sys.executable, args=["-m", "kingswalk.tools"])
    for r in asyncio.run(run(args.alarm_ids, chat_model(args.url, args.thinking_budget), server)):
        print(json.dumps(r))


if __name__ == "__main__":
    main()
