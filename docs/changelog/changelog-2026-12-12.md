# Changelog — 2026-12-12

## v0.5.0 — ready-to-run slices, slice speed measurement, Astra 6.3 tier

- **`new-slice.sh --ready CMD`** runs the first acceptance check inside the new worktree.
  On failure it prints the last 40 lines and exits 3, so a brief never hands over a
  checkout that does not run.
- **`new-slice.sh --copy PATH`** copies, not links, an ignored runtime file that tools must
  read as a real file inside the worktree. It warns when git does not ignore the copy.
- **`scripts/slice-speed.py`** measures whether delegated slices got faster after a rule
  change: time, tool calls, tokens, stash use, and environment fixes.
- **`reference/brief.md`**: the baseline is now required. Run every acceptance check on the
  slice's base commit before briefing and list the failing names. Each check names its run
  time and run budget. A new **Plan** item asks for three to seven steps from verified facts.
- **Model tiers**: the frontier Codex model in `reference/brief.md` is `gpt-6.3-astra`
  (was `gpt-6-astra`).

Synced from cskwork/skills@042a9cd. The new scripts were not re-run for this release.
