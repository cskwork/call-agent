# Changelog — 2026-12-02

## v0.4.3 — agy requests wait 30 minutes by default

- **agy default timeout 30m** (`reference/agy/call.md`, `patterns.md`, `templates.md`,
  `reference.md`): every documented call now passes `--print-timeout 30m0s` instead of
  3m or 5m, and the guide says never to go lower. A long high-effort prompt that was cut
  off at 10m ended with exit 3 (`DEADLINE_EXCEEDED`) and returned 0 bytes, so a short
  limit wastes the whole call.
- The guide now says to run agy in the background with stdout and stderr in separate
  files, because a host shell often caps a foreground command at 10 minutes.
- `reference.md` records that agy 1.5.21 itself defaults to `0s` (wait until the turn
  completes).
- Smoke tests keep their own short limits; they were not changed or run for this release.

Also included, already on `master` since v0.4.2: `5b8567f` streams Claude output on
Windows and ends child processes there (not re-verified for this release).
