"""Local integration check using a real installed fastsh. Requires Windows and python on PATH."""

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def rpc(proc, ident, method, params):
    req = {"jsonrpc": "2.0", "method": method, "params": params}
    if ident is not None:
        req["id"] = ident
    proc.stdin.write(json.dumps(req) + "\n")
    proc.stdin.flush()
    if ident is not None:
        for msg in proc.stdout:
            reply = json.loads(msg)
            if reply.get("id") == ident:
                if "error" in reply:
                    raise RuntimeError(reply["error"])
                return reply["result"]
        raise RuntimeError("MCP server disconnected early")
    return None


def check(proc, real):
    def tool(ident, tool_name="session", **kwargs):
        res = rpc(proc, ident, "tools/call", {"name": tool_name, "arguments": kwargs})
        if res.get("isError"):
            raise RuntimeError(res["content"][0]["text"])
        return res["content"][0]["text"]

    rpc(
        proc,
        1,
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "fasttrace-integration", "version": "0.1"},
        },
    )
    rpc(proc, None, "notifications/initialized", {})
    tools = rpc(proc, 2, "tools/list", {})["tools"]
    assert {t["name"] for t in tools} == {"run", "run_batch", "session"}
    session = next(t for t in tools if t["name"] == "session")
    assert "fastwait" in session["inputSchema"]["properties"]
    assert "FASTWAIT_OK" in tool(3, "run", cmd="echo FASTWAIT_OK")
    assert "TEST2" in tool(4, "run_batch", cmds=["echo TEST1", "echo TEST2"])
    timings = []
    for i in range(4):
        seconds = 10.7 if real else 0.8
        cmd = f'python -c "import time;time.sleep({seconds});print(87654)"'
        msg = tool(10 + i, action="start", cmd=cmd, fastwait=True)
        assert "still running" in msg, msg
        sid = re.search(r"session (s\d+) started", msg)[1]
        timings.append(int(re.search(r"\[(\d+)ms", msg)[1]))
        reply = tool(20 + i, action="read", id=sid, fastwait=True)
        assert "exited 0" in reply and reply.count("87654") == 1, reply
    print("session start ms:", timings, flush=True)
    base, cutoff = (9950, 2500) if real else (300, 280)
    assert min(timings[:3]) >= base and timings[3] < cutoff, timings
    msg = tool(30, action="start", cmd="cmd.exe /d /c echo done", fastwait=True)
    assert "exited 0" in msg
    msg = tool(
        31,
        action="start",
        cmd='python -c "import time;time.sleep(6)"',
        fastwait=True,
        wait_ms=25,
        wait_for="@exit",
    )
    assert "still running" in msg
    tool(32, action="kill", id=re.search(r"session (s\d+) started", msg)[1])
    print(
        "Tool list, command, batch, session, adaptive wait, read, short exit and kill passed."
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--real", action="store_true", help="Use normal 10s and 1s waits")
    cli.add_argument(
        "--archive", type=Path, help="Test a .pyz instead of the source tree"
    )
    args = cli.parse_args()
    target = [str(args.archive.resolve())] if args.archive else ["-m", "fasttrace"]
    options = (
        []
        if args.real
        else ["--base-ms", "320", "--early-ms", "65", "--read-ms", "2000"]
    )
    with tempfile.TemporaryDirectory() as tmp:
        argv = [sys.executable, *target, "serve", *options, "--root", tmp]
        with subprocess.Popen(
            argv,
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf8",
        ) as proc:
            try:
                check(proc, args.real)
            finally:
                proc.stdin.close()
                try:
                    proc.wait(5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                    raise
            assert proc.returncode == 0


if __name__ == "__main__":
    main()
