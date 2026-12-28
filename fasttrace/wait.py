"""Timing-only model. No command is saved or executed by the classifier."""

import re
from collections import defaultdict, deque
from dataclasses import dataclass

WEEK = 7 * 86400
PATTERNS = [
    ("remote", r"ssh|scp|rsync|sftp|paramiko|plink|sshpass|pscp|wsl(?:\.exe)?"),
    (
        "wait",
        r"sleep|Start-Sleep|setTimeout|Wait-Process|wait_for|waitForTimeout|time\.sleep",
    ),
    (
        "build/test",
        r"pytest|vitest|jest|unittest|tsc|eslint|cargo (?:clippy|test|build|check)|npm (?:run |)test|npm run (?:build|check|lint)|cmake|pnpm (?:build|typecheck|test)|ninja|msbuild|go (?:build|test)|gradle|latexmk|xelatex|pdflatex",
    ),
    ("python", r"python[0-9.]*|py|conda|uv run|jupyter|pip[0-9.]*"),
    (
        "network",
        r"fetch|websearch|curl|gh |Invoke-WebRequest|requests\.|https?://|git (?:clone|push|pull|fetch)|npm (?:ci|install)",
    ),
    ("git", r"git"),
    (
        "read",
        r"rg|fd|cat|ls|slice|outline|grep|find|wc|where|jq|stat|tail|head|Get-Content|Get-ChildItem|Test-Path",
    ),
    ("node", r"node|npm|deno"),
    ("shell", r"pwsh|powershell|cmd|bash"),
]
RULES = [
    (
        k,
        re.compile(
            r"\b(?:" + p + r")" + ("" if k == "network" else r"\b"), re.IGNORECASE
        ),
    )
    for k, p in PATTERNS
]


def family(command):
    if isinstance(command, str):
        for name, pat in RULES:
            if pat.search(command):
                return name
    return "other"


@dataclass(frozen=True)
class Policy:
    base: int = 10000
    early: int = 1000
    read: int = 30000

    def __post_init__(self):
        if not (0 < self.early < self.base <= 170000 and 0 < self.read <= 170000):
            raise ValueError(
                "Require 0 < early-ms < base-ms <= 170000 and 0 < read-ms <= 170000"
            )


class History:
    """Keep the last three resolved samples per scope and family, ordered by start time."""

    def __init__(self):
        self.samples = defaultdict(lambda: deque(maxlen=3))

    def observe(self, key, start, long):
        h = self.samples[key]
        if h and h[-1][0] > start:
            merged = sorted([*h, (start, long)], key=lambda z: z[0])[-3:]
            h.clear()
            h.extend(merged)
        else:
            h.append((start, long))

    def predict(self, key, now):
        h = self.samples.get(key)
        return bool(
            h and len(h) == 3 and all(now - WEEK <= t <= now and long for t, long in h)
        )


def replay(commands, policy):
    """Walk forward. Only reveal duration labels once the full base window has elapsed."""
    history = History()
    queue = deque()
    kinds = defaultdict(lambda: [0, 0])
    stats = {
        "eligible": 0,
        "selected": 0,
        "long": 0,
        "short": 0,
        "already_finished": 0,
        "overlap": 0,
        "active_followup": 0,
        "advance_s": 0.0,
        "baseline_over_base": 0,
        "baseline_short": 0,
    }
    for row in sorted(commands, key=lambda r: r.run):
        if row.wait_ms != policy.base:
            continue
        stats["eligible"] += 1
        key = row.scope, row.kind
        while queue and queue[0][0] + policy.base / 1000 < row.run:
            start, k, long = queue.popleft()
            history.observe(k, start, long)
        ms = (row.end - row.run) * 1000
        long = ms > policy.base
        stats["baseline_over_base"] += int(long)
        stats["baseline_short"] += int(policy.early < ms <= policy.base)
        if history.predict(key, row.run):
            stats["selected"] += 1
            kinds[row.kind][0] += 1
            kinds[row.kind][1] += int(long)
            if long:
                stats["long"] += 1
            elif ms > policy.early:
                stats["short"] += 1
            else:
                stats["already_finished"] += 1
            if row.next_model is not None and row.next_model < row.end - 0.05:
                stats["overlap"] += 1
                stats["advance_s"] += max(
                    0,
                    min(row.next_model - row.run, policy.base / 1000)
                    - policy.early / 1000,
                )
                stats["active_followup"] += int(row.other_work)
        queue.append((row.run, key, long))
    stats["advance_s"] = round(stats["advance_s"], 3)
    stats["by_kind"] = dict(sorted(kinds.items()))
    return stats
