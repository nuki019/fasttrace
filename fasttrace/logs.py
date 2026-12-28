"""Read-only adapters. Keep messages, commands, paths and raw IDs out of the report."""

import bisect
import hashlib
import json
import re
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime

from .wait import family


def connect(path):
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
    db.execute("PRAGMA query_only=ON")
    return db


def varint(buf, pos):
    value = 0
    for shift in range(0, 70, 7):
        if pos >= len(buf):
            break
        x = buf[pos]
        pos += 1
        value |= (x & 127) << shift
        if x < 128:
            return value, pos
    raise ValueError("truncated varint")


def fields(buf):
    """Decode only the flat wire fields used by the local step adapter."""
    if not isinstance(buf, bytes):
        return {}
    out = {}
    p = 0
    while p < len(buf):
        key, p = varint(buf, p)
        i, wire = key >> 3, key & 7
        if not 0 < i < 2**29:
            raise ValueError("field")
        if wire == 0:
            value, p = varint(buf, p)
        elif wire in (1, 2, 5):
            if wire == 2:
                size, p = varint(buf, p)
            else:
                size = 8 if wire == 1 else 4
            if size > len(buf) - p:
                raise ValueError("size")
            value = buf[p : p + size]
            p += size
        else:
            raise ValueError("unsupported wire")
        out[i] = value
    return out


def timestamp(buf):
    obj = fields(buf)
    s = obj.get(1)
    ns = obj.get(2, 0)
    if type(s) is int and 0 < s < 4102444800 and type(ns) is int and 0 <= ns < 10**9:
        return s + ns / 1e9
    return None


def day(t):
    return datetime.fromtimestamp(t).date().isoformat()


def mapping(val):
    return val if isinstance(val, dict) else {}


def decode_dict(inp):
    try:
        return mapping(json.loads(inp))
    except (TypeError, ValueError, RecursionError):
        return {}


def summary(values):
    import math

    a = sorted(values)

    def percentile(p):
        return round(a[math.ceil(len(a) * p) - 1], 4) if a else None

    return {
        "n": len(a),
        "p50": percentile(0.5),
        "p95": percentile(0.95),
        "total": round(sum(a), 3),
    }


@dataclass(slots=True)
class Step:
    scope: int
    index: int
    name: str
    created: float
    ready: float
    run: float
    end: float
    status: int = 3
    kind: str = "other"
    wait_ms: int = 0
    next_model: float | None = None
    other_work: bool = False


def inspect_step(scope, idx, typ, status, meta, since, until, seen, counts):
    raw = fields(meta)
    created = timestamp(raw.get(1))
    if not created:
        raise ValueError("timestamp")
    if not since <= created < until:
        return None
    ready, run, end = (timestamp(raw.get(k)) for k in (6, 32, 8))
    if not (ready and run and end and ready <= end and run <= end + 0.001):
        counts["untimed"] += 1
        return None
    data = raw.get(4, b"")
    if not isinstance(data, bytes):
        raise TypeError("metadata")
    key = (typ, created, ready, end, hashlib.blake2b(data, digest_size=16).digest())
    if key in seen:
        counts["duplicates"] += 1
        return None
    seen.add(key)
    step = Step(scope, idx, "model", created, ready, run, end, status)
    if typ == 132:
        fn = fields(data)
        name = fn.get(2, b"")
        name = name.decode("utf8", "ignore") if isinstance(name, bytes) else ""
        args = decode_dict(fn.get(3, b""))
        step.name = (
            name
            if name in {"search_web", "run_command", "read_file", "webview_browser"}
            else "other"
        )
        if name == "call_mcp_tool":
            server = args.get(
                "ServerName",
                args.get("server_name", args.get("server", args.get("serverName"))),
            )
            if server == "fastsh":
                step.name = "fastsh"
        if name == "run_command":
            step.kind = family(args.get("CommandLine"))
            ms = args.get("WaitMsBeforeAsync")
            if isinstance(ms, int):
                step.wait_ms = ms
    return step


def antigravity(root, since, until):
    counts = Counter()
    files = sorted(root.glob("*.db"), key=lambda f: f.stat().st_mtime, reverse=True)
    counts["files"] = len(files)
    all_rows = []
    seen = set()
    sql = """select idx,step_type,status,metadata from steps where step_type in (15,132)
           and status in (3,7) and metadata is not null order by idx"""
    for scope, path in enumerate(files):
        try:
            with closing(connect(path)) as db:
                for idx, typ, st, meta in db.execute(sql):
                    try:
                        item = inspect_step(
                            scope, idx, typ, st, meta, since, until, seen, counts
                        )
                        if item:
                            all_rows.append(item)
                    except (TypeError, ValueError, OverflowError):
                        counts["unrecognized"] += 1
        except (OSError, sqlite3.Error):
            counts["unreadable"] += 1
    return all_rows, dict(counts)


def group_steps(rows):
    scopes = defaultdict(list)
    for s in rows:
        scopes[s.scope].append(s)
    searches = []
    for steps in scopes.values():
        steps.sort(key=lambda s: s.index)
        starts = sorted(s.run for s in steps if s.name != "model")
        next_start = None
        group = []
        for s in reversed(steps):
            if s.name == "model":
                if len(group) > 1:
                    searches.append(sorted(group, key=lambda z: z.run))
                next_start = s.created
                group = []
            else:
                s.next_model = next_start
                if next_start is not None and next_start < s.end:
                    j = bisect.bisect_left(starts, next_start)
                    s.other_work = j < len(starts) and starts[j] < s.end
                if s.name == "search_web":
                    group.append(s)
    return searches


def reviews(root, since, until, counts):
    events = {"started": [], "completed": []}
    path = root / "logs_2.sqlite"
    if not path.is_file():
        counts["missing_review_db"] = 1
        return events
    try:
        with closing(connect(path)) as db:
            sql = """select ts,ts_nanos,feedback_log_body from logs
            where target='codex_app_server::outgoing_message' and ts>=? and ts<?
            and feedback_log_body like '%item/autoApprovalReview/%' order by ts,ts_nanos"""
            for s, n, text in db.execute(sql, (since, until)):
                m = re.search("item/autoApprovalReview/(started|completed)", text or "")
                if m:
                    events[m[1]].append(round(s * 1000 + n / 1e6))
    except (OSError, sqlite3.Error, ValueError, TypeError):
        counts["unreadable_reviews"] = 1
    return events


def match_review(events, a, b):
    marks = []
    for name in ("started", "completed"):
        ts = events[name]
        x = bisect.bisect_left(ts, a - 2)
        if bisect.bisect_right(ts, b + 2) - x != 1:
            return None
        marks.append(ts[x])
    start, stop = marks
    if stop >= start and start - a <= 100:
        return (stop - start) / 1000
    return None


def codex(root, since, until):
    path = root / "thread_history_1.sqlite"
    counts = Counter()
    batches = []
    fast = []
    compact = []
    by_day = Counter()
    threads = set()
    sampled = []
    residual = []
    if path.is_file():
        events = reviews(root, since, until, counts)
        sql = """select thread_id,item_type,started_at_ms,completed_at_ms,item_json
        from thread_items where started_at_ms>=? and started_at_ms<?
        and item_type in ('mcpToolCall','contextCompaction') and completed_at_ms>=started_at_ms"""
        try:
            with closing(connect(path)) as db:
                for tid, typ, a, b, raw in db.execute(
                    sql, (since * 1000, until * 1000)
                ):
                    span = (b - a) / 1000
                    if typ == "contextCompaction":
                        compact.append(span)
                        continue
                    item = decode_dict(raw)
                    if not item:
                        counts["unrecognized"] += 1
                    if (
                        item.get("server") != "fastsh"
                        or item.get("status") != "completed"
                    ):
                        continue
                    tool = item.get("tool")
                    if tool == "run_batch":
                        ms = item.get("durationMs")
                        if type(ms) not in (float, int) or not 0 <= ms < 1e12:
                            counts["untimed"] += 1
                            continue
                        by_day[day(a / 1000)] += 1
                        threads.add(tid)
                        row = (span, ms / 1000, span - ms / 1000)
                        batches.append(row)
                        if ms < 100:
                            fast.append(row)
                        match = match_review(events, a, b)
                        if match is not None:
                            sampled.append(match)
                            residual.append(abs(row[-1] - match))
                    elif (
                        tool == "session"
                        and mapping(item.get("arguments")).get("action") == "read"
                    ):
                        counts["reads"] += 1
                        parts = mapping(item.get("result")).get("content")
                        text = (
                            "\n".join(str(mapping(p).get("text", "")) for p in parts)
                            if isinstance(parts, list)
                            else ""
                        )
                        body = re.sub(
                            r"\[\d+ms\s*·\s*session[^\]]*\]", "", text
                        ).strip()
                        if not body and "running" in text.lower():
                            counts["blank_running"] += 1
        except (OSError, sqlite3.Error):
            counts["unreadable"] = 1
    else:
        counts["missing"] = 1

    def table(data):
        return {
            name: summary(r[j] for r in data)
            for j, name in enumerate(["span", "tool", "gap"])
        }

    return {
        "counts": dict(counts),
        "per_day": dict(sorted(by_day.items())),
        "threads": len(threads),
        "batches": table(batches),
        "short": table(fast),
        "compaction": summary(compact),
        "review": summary(sampled),
        "match_error": summary(residual),
    }
