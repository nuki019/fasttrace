import contextlib
import io
import json
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from fasttrace.__main__ import main
from fasttrace.analysis import analyze_ag, search_span
from fasttrace.bridge import Adapter
from fasttrace.logs import (
    Step,
    antigravity,
    codex,
    connect,
    fields,
    match_review,
    summary,
)
from fasttrace.wait import History, Policy, family, replay


def command(i, t, d, scope=0):
    return Step(scope, i, "run_command", t, t, t, t + d, kind="python", wait_ms=10000)


def vi(n):
    buf = bytearray()
    while n >= 128:
        buf.append(128 | (n & 127))
        n >>= 7
    buf.append(n)
    return bytes(buf)


def packet(i, v):
    return vi(8 * i + 2) + vi(len(v)) + v if isinstance(v, bytes) else vi(8 * i) + vi(v)


def step(t, name="run_command", cmd="never run this SECRET"):
    fn = packet(2, name.encode()) + packet(
        3, json.dumps({"CommandLine": cmd, "WaitMsBeforeAsync": 10000}).encode()
    )
    return b"".join(
        packet(i, packet(1, v)) for i, v in ((1, t), (6, t), (32, t), (8, t + 20))
    ) + packet(4, fn)


def ask(i=1, **kw):
    args = {"cmd": "python demo.py", "action": "start", "fastwait": True, **kw}
    return {
        "jsonrpc": "2.0",
        "id": i,
        "method": "tools/call",
        "params": {"name": "session", "arguments": args},
    }


def answer(i, state="pid 123 · wait_for timed out — session still running", ms=10002):
    return {
        "id": i,
        "result": {
            "content": [{"type": "text", "text": f"[{ms}ms · session s{i} · {state}]"}]
        },
    }


def arg(x):
    return x["params"]["arguments"]


class Timing(unittest.TestCase):
    def test_bad_policy(self):
        for a, b, c in [(100, 100, 100), (30, 0, 2), (50, 1, 170001)]:
            with self.assertRaises(ValueError):
                Policy(a, b, c)

    def test_first_three_calls_train(self):
        result = replay([command(i, i * 15, 20) for i in range(6)], Policy())
        self.assertEqual((result["selected"], result["long"]), (3, 3))

    def test_no_lookahead(self):
        self.assertEqual(
            replay([command(i, i, 40) for i in range(10)], Policy())["selected"], 0
        )

    def test_scope_expiry_and_negative(self):
        h = History()
        for n in range(3):
            h.observe("a", n, True)
        self.assertTrue(h.predict("a", 4))
        self.assertFalse(h.predict("b", 4))
        self.assertFalse(h.predict("a", 8 * 86400))
        h.observe("a", 3, False)
        self.assertFalse(h.predict("a", 4))

    def test_false_positive(self):
        rows = [command(i, 20 * i, d) for i, d in enumerate([11, 11, 11, 2, 15])]
        self.assertEqual(replay(rows, Policy())["short"], 1)
        rows[3].wait_ms = 100
        self.assertEqual(replay(rows, Policy())["eligible"], 4)

    def test_concurrency_respects_ready_time(self):
        g = [command(1, 0, 3), command(2, 3, 7), command(3, 10, 1)]
        g[1].ready = 1
        self.assertEqual(search_span(g), 11)
        self.assertEqual(search_span(g, 2), 11)
        g[2].ready = 0
        self.assertEqual(search_span(g, 2), 8)

    def test_overlap_only_until_next_model(self):
        a = command(0, 0, 60)
        model = Step(0, 1, "model", 10, 10, 10, 15)
        result = analyze_ag([a, model, command(2, 20, 12)], {}, Policy())
        self.assertEqual(result["overlap"], 1)
        self.assertTrue(a.other_work)

    def test_classification(self):
        self.assertEqual(family("cargo test"), "build/test")
        self.assertEqual(family("ssh host python script"), "remote")
        self.assertEqual(family("git clone https://invalid"), "network")
        self.assertEqual(family(None), "other")

    def test_empty_and_signed_gaps(self):
        self.assertIsNone(summary([])["p50"])
        self.assertEqual(summary([-2, 3, 5])["total"], 6)

    def test_review_ambiguous(self):
        marks = {"started": [2], "completed": [500]}
        self.assertAlmostEqual(match_review(marks, 1, 560), 0.498)
        marks["completed"].append(510)
        self.assertIsNone(match_review(marks, 1, 560))


class Protocol(unittest.TestCase):
    def setUp(self):
        self.clock = 0
        self.proxy = Adapter(clock=lambda: self.clock)

    def train(self):
        for n in range(3):
            msg = ask(n)
            self.assertTrue(self.proxy.outgoing(msg))
            self.assertEqual(arg(msg)["wait_ms"], 10000)
            self.clock += 11
            self.proxy.incoming(answer(n))

    def test_exit_and_prediction(self):
        self.train()
        msg = ask(5)
        self.proxy.outgoing(msg)
        self.assertEqual(arg(msg)["wait_ms"], 1000)
        self.assertEqual(arg(msg)["wait_for"], "@exit")
        self.proxy.incoming(answer(5, "exited 1", 100))
        msg = ask(6)
        self.proxy.outgoing(msg)
        self.assertEqual(arg(msg)["wait_ms"], 10000)

    def test_ignore_partial_exit_output(self):
        self.train()
        msg = ask(4)
        self.proxy.outgoing(msg)
        self.proxy.incoming(answer(4, ms=1000))
        self.clock += 3
        read = ask(5, action="read", id="s4")
        self.proxy.outgoing(read)
        self.assertEqual(arg(read)["wait_ms"], 30000)
        out = answer(4, "exited 0", 50)
        out["id"] = 5
        self.proxy.incoming(out)
        nxt = ask(6)
        self.proxy.outgoing(nxt)
        self.assertEqual(arg(nxt)["wait_ms"], 10000)

    def test_stale_prediction_resets(self):
        self.train()
        for i, budget in enumerate([1000, 1000, 1000, 10000], 4):
            msg = ask(i)
            self.proxy.outgoing(msg)
            self.assertEqual(arg(msg)["wait_ms"], budget)
            self.proxy.incoming(answer(i, ms=budget))
            self.clock += 20

    def test_explicit_overrides(self):
        for key, val in [("timeout_ms", 20), ("wait_ms", 0), ("wait_for", "port:4567")]:
            msg = ask(**{key: val})
            expected = dict(arg(msg))
            expected.pop("fastwait")
            self.proxy.outgoing(msg)
            self.assertEqual(arg(msg), expected)

    def test_no_opt_in_no_rewrite(self):
        x = ask()
        arg(x).pop("fastwait")
        for payload in [
            x,
            {"method": "notifications/cancelled", "params": {"requestId": 7}},
            {
                "id": 4,
                "method": "tools/call",
                "params": {"name": "run", "arguments": {"cmd": "echo ok"}},
            },
        ]:
            buf = json.dumps(payload).encode()
            self.assertEqual(self.proxy.line(buf, True), buf)
        self.assertEqual(self.proxy.line(b"bad frame", True), b"bad frame")

    def test_disabled_and_kill(self):
        for kw in [
            {"fastwait": False},
            {"action": "kill"},
            {"action": "write", "input": "z"},
        ]:
            msg = ask(**kw)
            self.proxy.outgoing(msg)
            self.assertNotIn("fastwait", arg(msg))
            self.assertNotIn("wait_ms", arg(msg))

    def test_schema(self):
        self.proxy.outgoing({"id": "a", "method": "tools/list"})
        reply = {
            "id": "a",
            "result": {
                "tools": [
                    {"name": name, "inputSchema": {"properties": {}}}
                    for name in ["run", "session"]
                ]
            },
        }
        self.assertTrue(self.proxy.incoming(reply))
        props = [t["inputSchema"]["properties"] for t in reply["result"]["tools"]]
        self.assertNotIn("fastwait", props[0])
        self.assertIn("fastwait", props[1])

    def test_no_retry_on_error(self):
        self.proxy.outgoing(ask())
        error = b'{"id":1,"error":{"code":-1}}\n'
        self.assertEqual(self.proxy.line(error, False), error)
        self.assertFalse(self.proxy.pending)
        self.assertFalse(self.proxy.history.samples)

    def test_concurrent_replies(self):
        for i in range(3):
            self.proxy.outgoing(ask(i))
            self.clock += 1
        self.proxy.incoming({"method": "ping", "id": 0})
        self.assertIn(0, self.proxy.pending)
        for i in (2, 0, 1):
            self.proxy.incoming(answer(i))
        msg = ask(4)
        self.proxy.outgoing(msg)
        self.assertEqual(arg(msg)["wait_ms"], 1000)


class Adapters(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.t = 1780000000

    def add_ag(self, name, meta):
        with contextlib.closing(sqlite3.connect(self.path / name)) as db:
            db.execute("create table steps(idx,step_type,status,metadata)")
            db.execute("insert into steps values(1,132,3,?)", (meta,))
            db.commit()

    def add_cx(self):
        path = self.path / "thread_history_1.sqlite"
        with contextlib.closing(sqlite3.connect(path)) as db:
            db.execute(
                "create table thread_items(thread_id,item_type,started_at_ms,completed_at_ms,item_json)"
            )
            obj = {
                "server": "fastsh",
                "tool": "run_batch",
                "durationMs": 15,
                "status": "completed",
                "arguments": {"cmd": "SECRET"},
            }
            for k in range(2):
                if k:
                    obj.update(
                        tool="session",
                        arguments={"action": "read"},
                        result={"content": [{"text": "[0ms · session s1 · running]"}]},
                    )
                db.execute(
                    'insert into thread_items values("private-project","mcpToolCall",?,?,?)',
                    (self.t * 1000, self.t * 1000 + 3000, json.dumps(obj)),
                )
            db.commit()
        return path

    def test_bad_wire(self):
        with self.assertRaises(ValueError):
            fields(b"\x12\xff")
        self.add_ag("bad.db", b"\x12\xff")
        (self.path / "broken.db").write_bytes(b"not a database")
        rows, stats = antigravity(self.path, 0, 2e9)
        self.assertEqual(rows, [])
        self.assertEqual(stats["unreadable"], 1)
        self.assertEqual(stats["unrecognized"], 1)

    def test_unique_and_interval(self):
        self.add_ag("one.db", step(self.t))
        self.add_ag("two.db", step(self.t))
        self.add_ag("excluded.db", step(self.t + 50))
        rows, stats = antigravity(self.path, self.t, self.t + 50)
        self.assertEqual(len(rows), 1)
        self.assertEqual(stats["duplicates"], 1)
        self.assertEqual(rows[0].wait_ms, 10000)
        self.assertNotIn("SECRET", repr(rows))

    def test_readonly(self):
        path = self.add_cx()
        with (
            contextlib.closing(connect(path)) as db,
            self.assertRaises(sqlite3.OperationalError),
        ):
            db.execute("delete from thread_items")
        stats = codex(self.path, self.t, self.t + 100)
        self.assertEqual(stats["short"]["gap"]["p50"], 2.985)
        self.assertEqual(stats["counts"]["blank_running"], 1)

    def test_export(self):
        self.add_cx()
        self.add_ag("one.db", step(self.t))
        html = self.path / "out.html"
        out = self.path / "out.json"
        args = [
            "report",
            "--codex-dir",
            str(self.path),
            "--ag-dir",
            str(self.path),
            "--days",
            "365",
            "--until",
            "2027-01-01",
            "-o",
            str(html),
            "--json",
            str(out),
        ]
        with (
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(main(args), 0)
            self.assertEqual(main(args), 2)
        for file in [html, out]:
            body = file.read_text(encoding="utf8")
            for term in [
                "SECRET",
                "private-project",
                str(self.path),
                "<script",
                "http://",
                "https://",
            ]:
                self.assertNotIn(term, body)
        self.assertEqual(json.loads(out.read_text())["antigravity"]["tools"], 1)


if __name__ == "__main__":
    unittest.main()
