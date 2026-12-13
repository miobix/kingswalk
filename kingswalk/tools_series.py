"""A fixed series of tool calls against the tools server, every answer checked against the first answer to the same
call. Run in the cluster while a tools pod is deleted: a lost or changed call fails the series."""

import argparse
import asyncio
import json
import sys
import time

from mcp import Client

from kingswalk import graph

WALKS = [("up", ["pipe"]), ("down", ["pipe"]), ("up", ["signal", "sense"])]


def leaves(e: BaseException) -> str:
    """The innermost errors of an exception group, which is all a task group reports."""
    if isinstance(e, BaseExceptionGroup):
        return "; ".join(leaves(x) for x in e.exceptions)
    return f"{type(e).__name__}: {e}"


def calls() -> list[tuple[str, dict]]:
    nodes = [n["id"] for n in json.loads(graph.GRAPH.read_text(encoding="utf-8"))["nodes"]]
    return [("trace", {"node": n, "direction": d, "kinds": k}) for n in nodes for d, k in WALKS]


async def series(url: str, n: int, fresh: bool, pause_s: float) -> dict:
    todo, seen, failed, changed = calls(), {}, [], []
    start = time.perf_counter()

    async def one(client, i):
        name, args = todo[i % len(todo)]
        try:
            if client is None:
                async with Client(url) as c:
                    got = (await c.call_tool(name, args)).model_dump_json()
            else:
                got = (await client.call_tool(name, args)).model_dump_json()
        except Exception as e:  # a lost call: the series records it and goes on
            failed.append({"call": i, "error": leaves(e)[:300]})
            return
        key = json.dumps([name, args], sort_keys=True)
        if seen.setdefault(key, got) != got:
            changed.append(i)

    async def run(client=None):
        for i in range(n):
            await one(client, i)
            if i + 1 == n or (i + 1) % max(1, n // 10) == 0:
                el = time.perf_counter() - start
                print(f"{i + 1}/{n} elapsed {el:.0f} s, eta {el / (i + 1) * (n - i - 1):.0f} s, failed {len(failed)}",
                      file=sys.stderr, flush=True)
            await asyncio.sleep(pause_s)

    crashed = None
    try:
        if fresh:
            await run()
        else:
            async with Client(url) as client:
                await run(client)
    except Exception as e:  # the session's own transport died: every call not yet made is lost with it
        crashed = leaves(e)[:300]
    return {"calls": n, "mode": "fresh" if fresh else "session", "failed": len(failed), "changed": len(changed),
            "crashed": crashed, "failures": failed[:5], "seconds": round(time.perf_counter() - start, 1)}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="python -m kingswalk.tools_series")
    ap.add_argument("--url", default="http://tools:8022/mcp")
    ap.add_argument("--n", type=int, default=400)
    ap.add_argument("--fresh", action="store_true", help="a new client per call (the API's way); default one session")
    ap.add_argument("--pause", type=float, default=0.05, help="seconds between calls")
    a = ap.parse_args(argv)
    out = asyncio.run(series(a.url, a.n, a.fresh, a.pause))
    print(json.dumps(out))
    sys.exit(1 if out["failed"] or out["changed"] or out["crashed"] else 0)


if __name__ == "__main__":
    main()
