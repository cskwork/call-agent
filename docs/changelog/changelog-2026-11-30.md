# Changelog — 2026-11-30

## v0.4.1 — Claude wrapper streaming, effort defaults, and stall protection

Fixes silent multi-minute hangs and hardcoded high-effort calls when delegating
to Claude Code (`claude-implement.sh`, `claude-plan.sh`, `claude-review.sh`,
`preflight-shell.sh`):

- **Default effort & overrides**: `claude-implement.sh`, `claude-plan.sh`, and
  `claude-review-stream.py` now default `--effort` to `medium` instead of
  hardcoded `high`, honoring per-wrapper overrides (`CLAUDE_IMPLEMENT_EFFORT`,
  `CLAUDE_PLAN_EFFORT`, `CLAUDE_REVIEW_EFFORT`) and shared `CLAUDE_EFFORT`.
- **Streaming progress + timeout + idle-stall detection**: added
  `scripts/claude-stream-parse.py`. `claude-implement.sh` and `claude-plan.sh`
  now stream `--verbose --output-format stream-json --include-partial-messages`,
  printing tool-use progress and cost/session lines to stderr instead of
  silently buffering until exit. Hard timeout exits `124`; silent idle stall
  exits `3` (matching `codex-async.sh`); non-zero/error exits print structured
  diagnostics instead of crashing with `JSONDecodeError`. `claude-review-stream.py`
  also adds idle-stall detection (`CLAUDE_REVIEW_IDLE_SECONDS`, exit `3`).
- **Safe invocation hygiene**: all Claude wrappers unset `CLAUDECODE` and close
  stdin on `claude` (`< /dev/null` / `subprocess.DEVNULL`) so nested or
  non-interactive runs never block waiting on stdin.
- **Brief input & workspace flags**: `claude-implement.sh` and `claude-plan.sh`
  now accept `--prompt-file <FILE>` and `-` (stdin), `CLAUDE_ADD_DIRS`
  (colon-separated extra `--add-dir` paths), and `CLAUDE_SKIP_MCP=1`
  (`--strict-mcp-config`, skipping MCP discovery when a broken MCP server
  stalls startup).
- **Offline tests**: extended `reference/claude/tests/smoke.sh` (`L1l`, `L1m`)
  and `test-review-stream.py` to cover effort precedence, `--prompt-file`,
  stdin `-`, `CLAUDE_SKIP_MCP`, `CLAUDE_ADD_DIRS`, streaming progress, idle
  stall (`exit 3`), and hard timeout (`exit 124`).
