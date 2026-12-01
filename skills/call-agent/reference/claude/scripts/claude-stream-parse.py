#!/usr/bin/env python3
"""Run or parse Claude Code stream-json with progress, timeout, idle-stall detection, and safe UTF-8 decoding."""

from __future__ import annotations

import argparse
import codecs
import json
import os
import signal
import subprocess
import sys
from typing import Any

from stream_io import StreamTimeout, read_stream, start_process, terminate_process


def parse_event(line: str) -> dict[str, Any] | None:
    try:
        value = json.loads(line)
    except json.JSONDecodeError:
        return None
    if isinstance(value, list):
        for item in reversed(value):
            if isinstance(item, dict) and (item.get("type") == "result" or "result" in item):
                return item
        return None
    return value if isinstance(value, dict) else None


def emit_progress(label: str, event: dict[str, Any], seen_tool_ids: set[str]) -> None:
    def report_block(block: Any) -> None:
        if not isinstance(block, dict) or block.get("type") != "tool_use":
            return
        tool_id = block.get("id")
        if isinstance(tool_id, str) and tool_id:
            if tool_id in seen_tool_ids:
                return
            seen_tool_ids.add(tool_id)
        print(f"[{label}] tool={block.get('name', 'unknown')}", file=sys.stderr, flush=True)

    etype = event.get("type")
    if etype == "stream_event":
        inner = event.get("event", {})
        if isinstance(inner, dict) and inner.get("type") == "content_block_start":
            report_block(inner.get("content_block"))
    elif etype == "assistant":
        msg = event.get("message", {})
        if isinstance(msg, dict) and isinstance(msg.get("content"), list):
            for block in msg["content"]:
                report_block(block)


def main() -> int:
    if os.name == "nt":
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--idle-timeout", type=int, default=180)
    parser.add_argument("--exec", dest="exec_mode", action="store_true",
                        help="Spawn the command after '--' in its own session (stdin=/dev/null).")
    parser.add_argument("--prompt-stdin", action="store_true",
                        help="Forward stdin to the command as a prompt.")
    parser.add_argument("cmd", nargs=argparse.REMAINDER)
    args = parser.parse_args()

    if args.prompt_stdin and not args.exec_mode:
        parser.error("--prompt-stdin requires --exec")

    process: subprocess.Popen[bytes] | None = None
    job = None
    if args.exec_mode:
        cmd = list(args.cmd)
        if cmd and cmd[0] == "--":
            cmd = cmd[1:]
        if not cmd:
            print(f"[{args.label}] missing command after --", file=sys.stderr)
            return 2
        env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}
        try:
            process, job = start_process(
                cmd,
                stdout=subprocess.PIPE,
                stderr=None,
                env=env,
                input_data=sys.stdin.buffer.read() if args.prompt_stdin else None,
            )
        except OSError as exc:
            print(f"[{args.label}] failed to launch command: {exc}", file=sys.stderr)
            return 127
        assert process.stdout is not None
        fd = process.stdout.fileno()

        def handle_sigterm(_signum: int, _frame: Any) -> None:
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            raise SystemExit(143)

        signal.signal(signal.SIGTERM, handle_sigterm)
    else:
        fd = sys.stdin.fileno()

    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")

    buffer = ""
    final_event: dict[str, Any] | None = None
    fallback_text_lines: list[str] = []
    seen_tool_ids: set[str] = set()

    def process_lines(text: str) -> None:
        nonlocal final_event
        for raw_line in text.split("\n"):
            stripped = raw_line.strip()
            if not stripped:
                continue
            event = parse_event(stripped)
            if event is None:
                fallback_text_lines.append(stripped)
                continue
            emit_progress(args.label, event, seen_tool_ids)
            if event.get("type") == "result" or (
                "result" in event and event.get("type") is None
            ):
                final_event = event

    try:
        for chunk in read_stream(fd, process, max(1, args.timeout), max(0, args.idle_timeout)):
            buffer += decoder.decode(chunk, final=False)
            if "\n" in buffer:
                head, buffer = buffer.rsplit("\n", 1)
                process_lines(head)
        buffer += decoder.decode(b"", final=True)
        if buffer:
            process_lines(buffer)
    except StreamTimeout as error:
        print(f"[{args.label}] {error}", file=sys.stderr, flush=True)
        return error.exit_code
    finally:
        terminate_process(process, job)

    raw_rc = process.returncode if process is not None else 0
    proc_rc = (128 - raw_rc) if (raw_rc is not None and raw_rc < 0) else (raw_rc or 0)
    if final_event is None:
        detail = " | ".join(fallback_text_lines[-3:])[:400] if fallback_text_lines else "no terminal result returned"
        print(f"[{args.label}] failed: {detail}", file=sys.stderr)
        return proc_rc if proc_rc else 1

    if final_event.get("is_error") or final_event.get("subtype") not in (None, "success"):
        errors = final_event.get("errors") or []
        detail = "; ".join(str(e) for e in errors) or str(final_event.get("result") or final_event.get("stop_reason") or "unknown failure")
        print(f"[{args.label}] failed: {detail[:600]}", file=sys.stderr)
        return proc_rc if proc_rc else 1

    if proc_rc:
        print(f"[{args.label}] Claude exited with status {proc_rc}", file=sys.stderr)
        return proc_rc

    cost = final_event.get("total_cost_usd")
    session_id = final_event.get("session_id", "")
    if cost is not None:
        try:
            cost_text = f"{float(cost):.4f}"
        except (TypeError, ValueError):
            cost_text = str(cost)
        print(f"[{args.label}] cost=${cost_text} session={session_id}", file=sys.stderr)

    print(final_event.get("result", ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
