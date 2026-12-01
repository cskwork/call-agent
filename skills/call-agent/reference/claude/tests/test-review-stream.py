#!/usr/bin/env python3
"""Offline regression tests for the bounded Claude review runner."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path


RUNNER = Path(sys.argv[1]).resolve() if len(sys.argv) == 2 else None
sys.argv = [sys.argv[0]]


class ClaudeReviewStreamTest(unittest.TestCase):
    def invoke(self, mode: str, *, max_diff_bytes: int = 10_000, timeout_seconds: int = 3, extra_env: dict[str, str] | None = None, instructions: str = "Review this change") -> tuple[subprocess.CompletedProcess[str], Path]:
        self.assertIsNotNone(RUNNER)
        temp_dir = Path(tempfile.mkdtemp(prefix="claude-review-test."))
        self.addCleanup(lambda: shutil.rmtree(temp_dir, ignore_errors=True))
        workspace = temp_dir / "workspace"
        workspace.mkdir()
        (workspace / "subprocess.py").write_text("raise RuntimeError('workspace import')", encoding="utf-8")
        bin_dir = temp_dir / "bin"
        bin_dir.mkdir()
        args_file = temp_dir / "claude-args.json"
        git_log = temp_dir / "git-args.txt"

        (bin_dir / "git").write_text(
            "import os, sys\n"
            "with open(os.environ['CLAUDE_REVIEW_TEST_GIT_LOG'], 'a', encoding='utf-8') as log:\n"
            "    print(' '.join(sys.argv[1:]), file=log)\n"
            "print('diff --git a/example.txt b/example.txt')\n"
            "print('+changed')\n",
            encoding="utf-8",
        )
        (bin_dir / "claude").write_text(
            textwrap.dedent(
                """\
                #!/usr/bin/env python3
                import json
                import os
                import sys
                import time

                with open(os.environ["CLAUDE_REVIEW_TEST_CLAUDE_ARGS"], "w", encoding="utf-8") as output:
                    json.dump(sys.argv[1:], output)
                if os.name == "nt":
                    with open(os.environ["CLAUDE_REVIEW_TEST_STDIN"], "wb") as output:
                        output.write(sys.stdin.buffer.read())
                if os.environ["CLAUDE_REVIEW_TEST_MODE"] == "hang":
                    time.sleep(30)
                print(json.dumps({"type": "stream_event", "event": {"type": "content_block_start", "content_block": {"type": "tool_use", "name": "Read"}}}))
                print(json.dumps({"type": "result", "subtype": "success", "result": "## Review\\nNo issue", "session_id": "test-session", "total_cost_usd": 0.01}))
                """
            ),
            encoding="utf-8",
        )
        environment = os.environ.copy()
        for key in (
            "CLAUDE_MODEL",
            "CLAUDE_REVIEW_MODEL",
            "CLAUDE_EFFORT",
            "CLAUDE_REVIEW_EFFORT",
            "CLAUDE_REVIEW_IDLE_SECONDS",
        ):
            environment.pop(key, None)
        environment.update(
            {
                "CLAUDE_REVIEW_TEST_STDIN": str(temp_dir / "review-stdin.txt"),
                "CLAUDE_REVIEW_TEST_CLAUDE_ARGS": str(args_file),
                "CLAUDE_REVIEW_TEST_GIT_LOG": str(git_log),
                "CLAUDE_REVIEW_TEST_MODE": mode,
                "CLAUDE_REVIEW_MAX_DIFF_BYTES": str(max_diff_bytes),
                "CLAUDE_REVIEW_TIMEOUT_SECONDS": str(timeout_seconds),
                "CLAUDE_REVIEW_MAX_BUDGET_USD": "0.10",
            }
        )
        if extra_env:
            environment.update(extra_env)
        launch_fixture = """
import os, runpy, subprocess, sys
from pathlib import Path

fixtures = Path(sys.argv.pop(1))
popen = subprocess.Popen
isfile = os.path.isfile

def fake_isfile(path):
    return Path(path).name in ("git.exe", "claude.exe") or isfile(path)

def fake_popen(argv, *args, **kwargs):
    command, *arguments = argv
    name = Path(command).stem
    if name in ("git", "claude"):
        argv = [sys.executable, str(fixtures / name), *arguments]
    elif command == sys.executable and len(arguments) > 3 and arguments[:2] == ["-I", "-c"] and Path(arguments[3]).stem == "claude":
        argv = [command, *arguments[:3], sys.executable, str(fixtures / "claude"), *arguments[4:]]
    return popen(argv, *args, **kwargs)

os.path.isfile = fake_isfile
subprocess.Popen = fake_popen
sys.argv.pop(0)
sys.argv[-1] = Path(sys.argv[-1]).read_text(encoding="utf-8")
sys.path.insert(0, str(Path(sys.argv[0]).parent))
runpy.run_path(sys.argv[0], run_name="__main__")
"""
        instruction_path = temp_dir / "instructions.txt"
        instruction_path.write_text(instructions, encoding="utf-8")
        completed = subprocess.run(
            [sys.executable, "-c", launch_fixture, str(bin_dir), str(RUNNER), str(workspace), str(instruction_path)],
            capture_output=True,
            text=True,
            env=environment,
            timeout=15,
        )
        return completed, temp_dir

    def test_streams_tool_progress_and_prints_final_result_once(self) -> None:
        completed, temp_dir = self.invoke("success")

        self.assertEqual(0, completed.returncode, completed.stderr)
        self.assertEqual("## Review\nNo issue\n", completed.stdout)
        self.assertIn("[claude-review] tool=Read", completed.stderr)
        self.assertIn("cost=$0.0100 session=test-session", completed.stderr)

        args = json.loads((temp_dir / "claude-args.json").read_text(encoding="utf-8"))
        self.assertIn("--safe-mode", args)
        self.assertIn("--strict-mcp-config", args)
        self.assertNotIn("--mcp-config", args)
        self.assertEqual("Read,Grep,Glob", args[args.index("--tools") + 1])
        self.assertEqual("Read Grep Glob", args[args.index("--allowedTools") + 1])
        self.assertNotIn("--max-turns", args)

        git_calls = (temp_dir / "git-args.txt").read_text(encoding="utf-8").splitlines()
        self.assertEqual(2, len(git_calls))
        self.assertTrue(all("diff" in call and "--no-ext-diff" in call and "--no-textconv" in call for call in git_calls))

    def test_review_keeps_large_prompt_intact(self) -> None:
        instructions = "detail-" * 7000
        completed, temp_dir = self.invoke("success", instructions=instructions)
        self.assertEqual(0, completed.returncode, completed.stderr)
        args = json.loads((temp_dir / "claude-args.json").read_text(encoding="utf-8"))
        prompt = (temp_dir / "review-stdin.txt").read_text(encoding="utf-8") if os.name == "nt" else args[-1]
        self.assertIn(instructions, prompt)
        self.assertIn("Trusted git diff", prompt)

    def test_times_out_without_returning_partial_success(self) -> None:
        completed, _ = self.invoke("hang", timeout_seconds=1)

        self.assertEqual(124, completed.returncode)
        self.assertEqual("", completed.stdout)
        self.assertIn("timeout after 1s", completed.stderr)

    def test_rejects_a_diff_over_the_explicit_cap_before_calling_claude(self) -> None:
        completed, temp_dir = self.invoke("success", max_diff_bytes=1)

        self.assertEqual(2, completed.returncode)
        self.assertIn("CLAUDE_REVIEW_MAX_DIFF_BYTES=1", completed.stderr)
        self.assertFalse((temp_dir / "claude-args.json").exists())

    def test_model_env_precedence_review_model_then_claude_model_then_default(self) -> None:
        for env, expected in (
            ({"CLAUDE_REVIEW_MODEL": "sonnet", "CLAUDE_MODEL": "haiku"}, "sonnet"),
            ({"CLAUDE_MODEL": "haiku"}, "haiku"),
            ({"CLAUDE_REVIEW_MODEL": "", "CLAUDE_MODEL": "fable"}, "fable"),
            ({}, "opus"),
        ):
            with self.subTest(env=env or "unset"):
                _, temp_dir = self.invoke("success", extra_env=env)
                args = json.loads((temp_dir / "claude-args.json").read_text(encoding="utf-8"))
                self.assertEqual(expected, args[args.index("--model") + 1])

    def test_effort_env_precedence_and_idle_stall(self) -> None:
        for env, expected in (
            ({"CLAUDE_REVIEW_EFFORT": "high", "CLAUDE_EFFORT": "low"}, "high"),
            ({"CLAUDE_EFFORT": "low"}, "low"),
            ({}, "medium"),
        ):
            with self.subTest(env=env or "unset"):
                _, temp_dir = self.invoke("success", extra_env=env)
                args = json.loads((temp_dir / "claude-args.json").read_text(encoding="utf-8"))
                self.assertEqual(expected, args[args.index("--effort") + 1])

        completed, _ = self.invoke("hang", timeout_seconds=10, extra_env={"CLAUDE_REVIEW_IDLE_SECONDS": "1"})
        self.assertEqual(3, completed.returncode)
        self.assertEqual("", completed.stdout)
        self.assertIn("stalled idle=", completed.stderr)


class ClaudeStreamParseTest(unittest.TestCase):
    def invoke(self, *options: str, input_bytes: bytes = b"") -> subprocess.CompletedProcess[bytes]:
        parser = RUNNER.with_name("claude-stream-parse.py")
        return subprocess.run(
            [sys.executable, str(parser), "--label", "test-stream", *options],
            input=input_bytes, capture_output=True, timeout=12,
            env={**os.environ, "PYTHONIOENCODING": "cp949" if os.name == "nt" else "utf-8"},
        )

    def test_reads_stdin_and_flushes_terminal_event_without_a_newline(self) -> None:
        result = "\uBB38\uD56D \U0001F4DA"
        event = json.dumps({"type": "result", "result": result}, ensure_ascii=False).encode()
        completed = self.invoke(input_bytes=event)
        self.assertEqual(0, completed.returncode, completed.stderr)
        self.assertEqual(result, completed.stdout.decode().strip())

    def test_forwards_large_prompt_without_putting_it_in_argv(self) -> None:
        payload = b"long brief\n" * 7000
        command = ("import hashlib,json,sys; "
                   "print(json.dumps(dict(type='result', result=hashlib.sha256(sys.stdin.buffer.read()).hexdigest())))")
        completed = self.invoke("--prompt-stdin", "--exec", "--", sys.executable, "-c", command, input_bytes=payload)
        self.assertEqual(0, completed.returncode, completed.stderr)
        self.assertEqual(hashlib.sha256(payload).hexdigest(), completed.stdout.decode().strip())

    def test_drains_subprocess_output_and_reports_progress(self) -> None:
        progress = {"type": "stream_event", "event": {"type": "content_block_start",
                    "content_block": {"type": "tool_use", "name": "Read"}}}
        payload = (json.dumps(progress) + "\n" +
                   json.dumps({"type": "result", "result": "done"})).encode()
        command = f"import os; os.write(1, {payload!r})"
        completed = self.invoke("--exec", "--", sys.executable, "-c", command)
        self.assertEqual(0, completed.returncode, completed.stderr)
        self.assertEqual(b"done", completed.stdout.strip())
        self.assertIn(b"tool=Read", completed.stderr)

    def test_timeout_and_idle_refuse_partial_success(self) -> None:
        for timeout, idle, code, reason in ((1, 10, 124, b"timeout"), (10, 1, 3, b"stalled")):
            with self.subTest(reason=reason):
                command = "import os,time; os.write(1, b'{\"type\":\"result\",\"result\":\"early\"}\\n'); time.sleep(30)"
                completed = self.invoke(
                    "--timeout", str(timeout), "--idle-timeout", str(idle),
                    "--exec", "--", sys.executable, "-c", command,
                )
                self.assertEqual(code, completed.returncode, completed.stderr)
                self.assertEqual(b"", completed.stdout)
                self.assertIn(reason, completed.stderr)


if __name__ == "__main__":
    unittest.main()
