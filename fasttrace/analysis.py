"""Offline comparisons. The scheduler consumes times only, never stored commands."""

import itertools
from collections import Counter
from dataclasses import asdict
from datetime import datetime
from heapq import heappop, heappush

from .logs import antigravity, codex, day, group_steps, summary
from .wait import replay


def duration(s):
    return max(0, s.end - s.run)


def search_span(group, slots=None):
    start = group[0].run
    if not slots:
        return max(s.end for s in group) - start
    free = [start] * slots
    for s in group:
        at = max(s.ready, heappop(free))
        heappush(free, at + duration(s))
    return max(free) - start


def analyze_ag(rows, counts, policy):
    groups = group_steps(rows)
    commands = [s for s in rows if s.name == "run_command"]
    actual = [search_span(g) for g in groups]
    alternatives = {}
    for c in (2, 3):
        new = [search_span(g, c) for g in groups]
        alternatives[str(c)] = {
            "span": summary(new),
            "delta_s": round(sum(actual) - sum(new), 3),
        }
    tools = [s for s in rows if s.name != "model"]
    timeouts = [
        s
        for s in tools
        if s.name == "fastsh" and s.status == 7 and 179 <= duration(s) <= 181
    ]
    return {
        "counts": counts,
        "tools": len(tools),
        "models": len(rows) - len(tools),
        "per_day": dict(sorted(Counter(day(s.created) for s in tools).items())),
        "reports": len({s.scope for s in rows}),
        "failed": sum(s.status == 7 for s in tools),
        "near180": summary(duration(s) for s in timeouts),
        "commands": len(commands),
        "overlap": sum(
            s.next_model is not None and s.next_model < s.end - 0.05 for s in commands
        ),
        "wait": replay(commands, policy),
        "searches": {
            "actual": summary(actual),
            "alternatives": alternatives,
            "multi_queries": sum(len(g) for g in groups),
            "parallel_pairs": sum(
                b.run < a.end - 0.05 for g in groups for a, b in itertools.pairwise(g)
            ),
        },
        "durations": {
            k: summary(duration(s) for s in tools if s.name == k)
            for k in ("search_web", "fastsh", "read_file", "webview_browser")
        },
    }


def analyze(codex_root, ag_root, start, end, policy):
    if start >= end:
        raise ValueError("Empty interval")
    result = {
        "schema": 1,
        "start": datetime.fromtimestamp(start).isoformat(timespec="seconds"),
        "end_exclusive": datetime.fromtimestamp(end).isoformat(timespec="seconds"),
        "policy": asdict(policy),
    }
    result["codex"] = codex(codex_root, start, end)
    rows, counts = antigravity(ag_root, start, end)
    result["antigravity"] = analyze_ag(rows, counts, policy)
    return result
