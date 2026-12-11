#!/usr/bin/env python3
"""slice-speed.py - measure delegated implementation slices before and after a rule change.

Reads the subagent transcripts Claude Code keeps on this machine
(~/.claude/projects/<project>/<session>/subagents/agent-*.jsonl + .meta.json) and reports,
per cohort (launched before / after --since):

  minutes      wall clock, first to last transcript record
  tools        tool calls the slice made
  tokens       input + cache-write + cache-read + output tokens over all its requests
               (a cost proxy dominated by cache reads; compare cohorts, not absolute cost)
  stash        `git stash` commands (re-proving a failure was pre-existing)
  envfix       commands that patch the environment (fs.allow, playwright install,
               cp of runtime folders, npm install/ci) - setup the brief should have done

A slice counts as an implementation slice when its prompt names a worktree, branch or
commit and it is not a research / read-only task. Use --all to see every subagent and
--list to print each slice so the classification can be checked by hand.

Usage: slice-speed.py --since 2026-12-05T09:30 [--projects DIR] [--all] [--list] [--json]
"""
import argparse
import json
import re
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

IMPL = re.compile(r"worktree|commit (your|the|it|on)|feat/|fix/|slice/", re.I)
NOT_IMPL = re.compile(r"research task|read-only|do not edit any|review only|explore", re.I)
# Work that is not building or fixing code even when it commits: research, releases, store submissions, docs.
NOT_IMPL_DESC = re.compile(r"research|조사|release|submit|archive|document|judge|review|wrap .* for app store|rating", re.I)
STASH = re.compile(r"\bgit stash\b")
ENVFIX = re.compile(r"fs\.allow|playwright install|npm (ci|install)\b|cp -R [^|;]*runtime|with-chrome")


def ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def first_prompt(recs):
    for r in recs:
        m = r.get("message") or {}
        if r.get("type") == "user":
            c = m.get("content")
            if isinstance(c, str):
                return c
            if isinstance(c, list):
                return " ".join(x.get("text", "") for x in c if isinstance(x, dict))
    return ""


def measure(path):
    recs = []
    for line in path.open(encoding="utf-8", errors="replace"):
        try:
            recs.append(json.loads(line))
        except ValueError:
            continue
    stamps = [ts(r["timestamp"]) for r in recs if r.get("timestamp")]
    if len(stamps) < 2:
        return None
    meta_p = path.with_suffix(".meta.json")
    meta = json.loads(meta_p.read_text()) if meta_p.exists() else {}
    tools = tokens = stash = envfix = 0
    for r in recs:
        if r.get("type") != "assistant":
            continue
        m = r.get("message") or {}
        u = m.get("usage") or {}
        tokens += sum(u.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens"))
        for c in m.get("content") or []:
            if isinstance(c, dict) and c.get("type") == "tool_use":
                tools += 1
                cmd = json.dumps(c.get("input", {}), ensure_ascii=False)
                stash += bool(STASH.search(cmd))
                envfix += bool(ENVFIX.search(cmd))
    prompt = first_prompt(recs)
    return {
        "file": str(path),
        "start": min(stamps),
        "minutes": (max(stamps) - min(stamps)).total_seconds() / 60,
        "tools": tools,
        "tokens": tokens,
        "stash": stash,
        "envfix": envfix,
        "description": meta.get("description", ""),
        "model": meta.get("pickedEffortModel") or meta.get("model", ""),
        "finished": meta.get("finished"),
        "impl": bool(IMPL.search(prompt)) and not NOT_IMPL.search(prompt[:400]) and not NOT_IMPL_DESC.search(meta.get("description", "")),
    }


def summary(rows):
    if not rows:
        return {"n": 0}
    med = lambda k: statistics.median(r[k] for r in rows)
    return {
        "n": len(rows),
        "minutes": round(med("minutes"), 1),
        "tools": med("tools"),
        "tokens_k": round(med("tokens") / 1000),
        "stash_share": round(sum(r["stash"] > 0 for r in rows) / len(rows), 2),
        "envfix_share": round(sum(r["envfix"] > 0 for r in rows) / len(rows), 2),
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--since", required=True, help="ISO time the rule change took effect (local time if no zone)")
    ap.add_argument("--projects", default=str(Path.home() / ".claude" / "projects"))
    ap.add_argument("--all", action="store_true", help="include non-implementation subagents")
    ap.add_argument("--list", action="store_true", help="print every counted slice")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    since = datetime.fromisoformat(a.since)
    if since.tzinfo is None:
        since = since.astimezone()
    since = since.astimezone(timezone.utc)

    rows = [r for p in Path(a.projects).glob("*/*/subagents/agent-*.jsonl") if (r := measure(p))]
    if not a.all:
        rows = [r for r in rows if r["impl"]]
    before = [r for r in rows if r["start"] < since]
    after = [r for r in rows if r["start"] >= since]
    out = {"since": since.isoformat(), "before": summary(before), "after": summary(after)}
    if a.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print(f"slices launched before / after {since.isoformat()} (medians)")
        print(f"{'cohort':<8}{'n':>5}{'minutes':>10}{'tools':>8}{'tokens(k)':>11}{'stash%':>9}{'envfix%':>9}")
        for name, s in (("before", out["before"]), ("after", out["after"])):
            if s["n"]:
                print(f"{name:<8}{s['n']:>5}{s['minutes']:>10}{s['tools']:>8}{s['tokens_k']:>11}{s['stash_share']*100:>8.0f}%{s['envfix_share']*100:>8.0f}%")
            else:
                print(f"{name:<8}{0:>5}")
    if a.list:
        for r in sorted(rows, key=lambda r: r["start"]):
            print(f"{r['start']:%Y-%m-%d %H:%M} {r['minutes']:6.1f}m {r['tools']:4d}t {r['tokens']//1000:6d}k stash={r['stash']} env={r['envfix']} {'impl' if r['impl'] else '----'} {r['description'][:60]}", file=sys.stderr)


if __name__ == "__main__":
    main()
