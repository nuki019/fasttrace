"""An opt-in, one-to-one stdio bridge. No evaluation, replay, retries or background reads."""

import contextlib
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from .wait import History, Policy, family

ADVICE = (
    "Opt in for noninteractive commands only. On session start, wait for exit with a "
    "history-based foreground budget. On read, wait longer for exit. A still-running "
    "reply is not completion. Use its id for read or kill. Existing wait options win."
)
FOOTER = re.compile(r"\[(\d+)ms\s*·\s*session\s+(s\d+)\s*·\s*([^\]\r\n]*)\]\s*\Z")


class Adapter:
    """Updates are serialized, but MCP calls, progress and cancellations remain concurrent."""

    def __init__(self, policy=None, clock=time.monotonic):
        self.policy = policy or Policy()
        self.history = History()
        self.clock = clock
        self.pending = {}
        self.probes = {}
        self.early_sessions = {}
        self.lock = threading.Lock()

    def outgoing(self, msg):
        """Client -> server. Return whether a new JSON encoding is needed."""
        method = msg.get("method")
        ident = msg.get("id")
        if type(ident) not in (int, str):
            return False
        if method == "tools/list":
            self.pending[ident] = "list"
            return False
        params = msg.get("params")
        if (
            method != "tools/call"
            or not isinstance(params, dict)
            or params.get("name") != "session"
        ):
            return False
        args = params.get("arguments")
        if not isinstance(args, dict):
            return False
        action = args.get("action")
        sid = args.get("id")
        if (
            action in ("read", "kill")
            and isinstance(sid, str)
            and sid in self.early_sessions
        ):
            self.pending[ident] = ("check", sid)
        if "fastwait" not in args:
            return False
        selected = args.pop("fastwait")
        if (
            selected is not True
            or action not in ("start", "read")
            or any(
                args.get(k) is not None for k in ("timeout_ms", "wait_ms", "wait_for")
            )
        ):
            return True
        if action == "read":
            args.update(wait_for="@exit", wait_ms=self.policy.read)
            return True
        if not isinstance(args.get("cmd"), str):
            return True
        scope = args.get("cwd") or os.getcwd()
        if not isinstance(scope, str):
            return True
        key = (
            hashlib.blake2b(
                os.fsencode(os.path.normcase(os.path.abspath(scope))), digest_size=16
            ).digest(),
            family(args["cmd"]),
        )
        now = self.clock()
        early = self.history.predict(key, now) and self.probes.get(key, 0) < 3
        self.probes[key] = self.probes.get(key, 0) + 1 if early else 0
        ms = self.policy.early if early else self.policy.base
        args.update(wait_for="@exit", wait_ms=ms)
        self.pending[ident] = ("start", key, now, early)
        return True

    def incoming(self, msg):
        """Server -> client. Observe terminal footers without changing command output."""
        ident = msg.get("id")
        if "method" in msg or type(ident) not in (int, str):
            return False
        info = self.pending.pop(ident, None)
        result = msg.get("result")
        if info is None or not isinstance(result, dict) or result.get("isError"):
            return False
        if info == "list":
            for tool in result.get("tools", []):
                if tool.get("name") == "session":
                    props = tool["inputSchema"]["properties"]
                    if "fastwait" not in props:
                        props["fastwait"] = {"type": "boolean", "description": ADVICE}
                        return True
            return False
        texts = [
            c.get("text", "")
            for c in result.get("content", [])
            if c.get("type") == "text"
        ]
        footer = FOOTER.search(texts[-1]) if texts else None
        if info[0] == "check":
            sid = info[1]
            if footer and sid == footer[2] and "exited " in footer[3]:
                pair = self.early_sessions.pop(sid, None)
                if pair and self.clock() - pair[1] < self.policy.base / 1000:
                    self.history.observe(*pair, False)
            return False
        _, key, start, early = info
        if not footer:
            return False
        state = footer[3]
        if "exited " in state:
            self.history.observe(key, start, False)
        elif "session still running" in state:
            if early:
                if len(self.early_sessions) >= 256:
                    self.early_sessions.pop(next(iter(self.early_sessions)))
                self.early_sessions[footer[2]] = (key, start)
            elif int(footer[1]) >= self.policy.base * 0.95:
                self.history.observe(key, start, True)
        return False

    def line(self, data, request):
        try:
            msg = json.loads(data)
            if not isinstance(msg, dict):
                return data
            with self.lock:
                changed = self.outgoing(msg) if request else self.incoming(msg)
            if changed:
                return (
                    json.dumps(msg, separators=(",", ":"), ensure_ascii=True).encode(
                        "ascii"
                    )
                    + b"\n"
                )
        except (
            ValueError,
            TypeError,
            KeyError,
            RecursionError,
            OSError,
            AttributeError,
        ):
            # Never manufacture a successful reply, or execute a failed request twice.
            pass
        return data


def default_exe():
    if "LOCALAPPDATA" in os.environ:
        return Path(os.environ["LOCALAPPDATA"]) / "fastsh" / "fastsh.exe"
    return None


def serve(exe, root, policy):
    if not exe or not exe.is_absolute() or not exe.is_file():
        raise ValueError(
            "Use --fastsh with an absolute path to the installed executable."
        )
    command = [str(exe), "mcp"]
    if root is not None:
        command.extend(["--root", str(root)])
    proxy = Adapter(policy)
    with subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as proc:

        def feed():
            # Raw FD reads avoid holding a Python stdin lock during child shutdown.
            try:
                buf = bytearray()
                while chunk := os.read(sys.stdin.fileno(), 65536):
                    buf.extend(chunk)
                    start = 0
                    while (i := buf.find(b"\n", start)) != -1:
                        proc.stdin.write(proxy.line(bytes(buf[start : i + 1]), True))
                        proc.stdin.flush()
                        start = i + 1
                    del buf[:start]
            except (OSError, ValueError):
                pass
            finally:
                with contextlib.suppress(OSError):
                    proc.stdin.close()

        worker = threading.Thread(target=feed, daemon=True)
        worker.start()
        try:
            for data in proc.stdout:
                sys.stdout.buffer.write(proxy.line(data, False))
                sys.stdout.buffer.flush()
        finally:
            if proc.poll() is None:
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.terminate()
            worker.join(0.3)
        return proc.wait()
