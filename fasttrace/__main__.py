"""Usage: python -m fasttrace report | serve."""

import json
import sys
from argparse import ArgumentParser
from datetime import datetime, timedelta
from pathlib import Path

from . import __version__
from .analysis import analyze
from .bridge import default_exe, serve
from .wait import Policy


def parse_date(value):
    return datetime.strptime(value, "%Y-%m-%d")


def arguments():
    parser = ArgumentParser(
        prog="fasttrace", description="Local traces and opt-in adaptive fastsh sessions"
    )
    parser.add_argument(
        "--version", action="version", version="FastTrace " + __version__
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    report = sub.add_parser(
        "report", help="Read local logs, replay scheduling and export aggregates"
    )
    end = report.add_mutually_exclusive_group()
    end.add_argument(
        "--until",
        type=parse_date,
        help="Exclusive end YYYY-MM-DD in local time (default: today 00:00)",
    )
    end.add_argument("--now", action="store_true", help="Include today, ending now")
    report.add_argument("--days", type=int, default=30)
    report.add_argument("--codex-dir", type=Path, default=Path.home() / ".codex")
    report.add_argument(
        "--ag-dir",
        type=Path,
        default=Path.home() / ".gemini" / "antigravity" / "conversations",
    )
    report.add_argument("--out", "-o", type=Path, default=Path("fasttrace-report.html"))
    report.add_argument("--json", type=Path, help="Also save numeric data as JSON")
    report.add_argument(
        "--force", action="store_true", help="Replace existing report files"
    )
    server = sub.add_parser(
        "serve",
        help="Launch one local fastsh MCP server with optional session.fastwait",
    )
    server.add_argument("--fastsh", type=Path, default=default_exe())
    server.add_argument("--root", type=Path, help="Passed to fastsh mcp --root")
    for p in (server, report):
        p.add_argument(
            "--base-ms",
            type=int,
            default=10000,
            help="Standard foreground budget (historical WaitMsBeforeAsync for report)",
        )
        p.add_argument("--early-ms", type=int, default=1000)
    server.add_argument("--read-ms", type=int, default=30000)
    return parser


def report(args, policy):
    from .ui import render

    if not 1 <= args.days <= 3650:
        raise ValueError("days must be between 1 and 3650")
    for path, ext in [(args.out, ".html"), (args.json, ".json")]:
        if path is None:
            continue
        if path.suffix.lower() != ext or path.is_symlink():
            raise ValueError("Expected a regular " + ext + " report file")
        if not path.parent.is_dir():
            raise ValueError("Output directory does not exist")
        if path.exists() and not args.force:
            raise ValueError("Report exists. Choose a new file or use --force.")
    today = datetime.now()
    end = (
        today
        if args.now
        else args.until or today.replace(hour=0, minute=0, second=0, microsecond=0)
    )
    start = end - timedelta(days=args.days)
    print(
        f"Reading local logs, {start} to {end.replace(microsecond=0)} (exclusive)...",
        file=sys.stderr,
    )
    stats = analyze(
        args.codex_dir, args.ag_dir, start.timestamp(), end.timestamp(), policy
    )
    cx = stats["codex"]
    ag = stats["antigravity"]
    n = cx["batches"]["span"]["n"]
    if not (n or cx["compaction"]["n"] or cx["counts"].get("reads") or ag["tools"]):
        raise ValueError(
            "No usable events. Check the date range, permissions and schema versions."
        )
    page = render(stats)
    for path, text in [
        (args.out, page),
        (args.json, json.dumps(stats, indent=2, allow_nan=False) + "\n"),
    ]:
        if path:
            with path.open("w" if args.force else "x", encoding="utf8") as out:
                out.write(text)
    w = ag["wait"]
    print(
        f"Codex batches {n}, Antigravity tools {ag['tools']}. FastWait long / selected: {w['long']} / {w['selected']}."
    )
    print("HTML:", args.out)
    if args.json:
        print("JSON:", args.json)
    return 0


def main(argv=None):
    parser = arguments()
    args = parser.parse_args(argv)
    try:
        p = Policy(args.base_ms, args.early_ms, getattr(args, "read_ms", 30000))
        if args.cmd == "serve":
            return serve(args.fastsh, args.root, p)
        return report(args, p)
    except (ValueError, OSError) as err:
        print("fasttrace:", err, file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
