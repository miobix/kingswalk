import asyncio
import itertools
import json

import httpx
import openai
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, ToolMessage

from kingswalk import agent, tools
from test_tools import conn, first  # noqa: F401 (fixtures)


class Scripted(GenericFakeChatModel):
    """Replays AI messages in order and records what the model was shown each turn."""

    seen: list = []

    def bind_tools(self, tool_list, **kwargs):
        return self

    def _generate(self, messages, *args, **kwargs):
        self.seen.append(list(messages))
        return super()._generate(messages, *args, **kwargs)


def call(name, args, i, prompt_tokens=100):
    return AIMessage("", tool_calls=[{"name": name, "args": args, "id": f"c{i}"}],
                     usage_metadata={"input_tokens": prompt_tokens, "output_tokens": 20, "total_tokens": 0})


def run(model, db_url, alarm_ids=("det-1",)):
    return asyncio.run(agent.run(list(alarm_ids), model, tools.build_server(db_url)))


def tool_results(model):
    return [m.content for m in model.seen[-1] if isinstance(m, ToolMessage)]


def test_agent_calls_tools_over_mcp_and_parses_its_answer(conn, db_url):  # noqa: F811
    final = AIMessage("The A feed is lost (ARR-XMEAS(1)-LO).\n**Fault:** 6\nRecords: ARR-XMEAS(1)-LO, ARR-XMV(3)-HI\n"
                      "Unit: FEED-A", usage_metadata={"input_tokens": 900, "output_tokens": 40, "total_tokens": 0})
    model = Scripted(messages=iter([call("alarm_lookup", {"alarm_id": "det-1"}, 1, 300),
                                    call("procedure_search", {"alarm_id": "det-1"}, 2, 500),
                                    call("alarm_lookup", {"alarm_id": "det-1"}, 3, 700), final]), seen=[])
    (got,) = run(model, db_url)
    assert got["status"] == "final"
    assert (got["fault"], got["records"], got["unit"]) == (6, ["ARR-XMEAS(1)-LO", "ARR-XMV(3)-HI"], "FEED-A")
    assert [s["prompt_tokens"] for s in got["steps"]] == [300, 500, 700, 900] and got["max_prompt_tokens"] == 900
    assert [s["tool_calls"] for s in got["steps"]] == [["alarm_lookup"], ["procedure_search"], ["alarm_lookup"], []]
    lookup, search, repeat = tool_results(model)
    assert lookup.startswith('{"alarm_id":"det-1"') and json.loads(lookup)["source"] == "detector"  # compact JSON
    assert len(json.loads(search)) == 3  # the tool's default k
    assert repeat == agent.REPEAT and [c["result"] for c in got["tool_calls"]] == [lookup, search, repeat]
    system = model.seen[0][0].content
    assert f"at most {agent.MAX_TOOL_CALLS} tool calls" in system and tools.INSTRUCTIONS in system


def test_calls_past_the_cap_are_not_run_and_a_loop_ends_as_step_cap(conn, db_url):  # noqa: F811
    endless = (call("alarm_lookup", {"alarm_id": f"x-{i}"}, i) for i in itertools.count())
    model = Scripted(messages=endless, seen=[])
    (got,) = run(model, db_url)
    assert got["status"] == "step cap" and got["fault"] is None and got["text"] == ""
    results = [c["result"] for c in got["tool_calls"]]
    assert results[0].endswith("no alarm 'x-0'")  # a tool error goes back to the model as text
    assert all("no alarm" in r for r in results[:agent.MAX_TOOL_CALLS])
    assert results[agent.MAX_TOOL_CALLS:] == [agent.SPENT] * 2  # the step cap allows two refused calls, then stops


def test_a_rejected_request_is_a_non_answer(conn, db_url):  # noqa: F811
    class Rejecting(Scripted):
        def _generate(self, messages, *args, **kwargs):
            response = httpx.Response(400, request=httpx.Request("POST", "http://127.0.0.1:8021/v1/chat/completions"))
            raise openai.BadRequestError("maximum context length is 8192 tokens", response=response, body=None)

    (got,) = run(Rejecting(messages=iter([]), seen=[]), db_url)
    assert got["status"].startswith("rejected: maximum context length") and got["steps"] == []


def test_parse_reads_the_last_closing_lines():
    assert agent.parse("Fault: IDV(6) - A feed loss\nRecords: ARR-XMEAS(1)-LO ARR-XMV(3)-HI.\nUnit: `XMV(10)`") == {
        "fault": 6, "records": ["ARR-XMEAS(1)-LO", "ARR-XMV(3)-HI"], "unit": "XMV(10)"}
    assert agent.parse("Fault: 3\nlater...\nFault: 0\nRecords: none") == {"fault": 0, "records": [], "unit": None}
    assert agent.parse("Fault: 21\nUnit:") == {"fault": None, "records": [], "unit": None}
    assert agent.parse("**Unit:** XMV(8) (based on the contributing signals)")["unit"] == "XMV(8)"  # seen live
    assert agent.parse("no closing lines") == {"fault": None, "records": [], "unit": None}


def test_chat_model_sends_the_thinking_budget():
    on, off = agent.chat_model(thinking_budget=256), agent.chat_model(thinking_budget=0)
    assert on.extra_body == {"chat_template_kwargs": {"enable_thinking": True}, "thinking_token_budget": 256}
    assert off.extra_body["chat_template_kwargs"] == {"enable_thinking": False}
    assert on.max_tokens == 1024 and agent.chat_model(max_tokens=4096).max_tokens == 4096


def test_unit_line_lists_every_gold_unit_and_no_sensor():
    gold = json.loads((agent.query.GRAPH_FILE.parent / "gold_faults.json").read_text(encoding="utf-8"))["faults"]
    assert {u for f in gold.values() for u in f["units"]} <= set(agent.UNITS)
    assert len(agent.UNITS) == 27 and not any(u.startswith(("XMEAS", "CTRL")) for u in agent.UNITS)
    assert "XMV(10)" in agent.CLOSING and "STRIPPER" in agent.CLOSING


def test_progress_prints_at_each_tenth(capsys):
    for i in range(1, 341):
        agent.progress(i, 340, 0.0)
    lines = capsys.readouterr().err.splitlines()
    assert [ln.split()[0] for ln in lines] == [f"{34 * k}/340" for k in range(1, 11)] and "eta" in lines[0]
