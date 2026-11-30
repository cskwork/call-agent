# Changelog — 2026-12-01

## v0.4.2 — Briefs draw checks from a check map and name each failure's kind

Delegated slices used to repeat the orchestrator's full test suite and to blame
functional failures on a busy host. The brief standard now prevents both:

- **Acceptance from the check map** (`reference/brief.md`, field 1): when the project
  keeps `docs/check-map.md` (the `verification-planning` skill's format), a slice's
  acceptance checks are the slice-tier rows `checkmap.py plan --tier slice` selects for
  its owned paths. Integration and gate rows stay with the orchestrator and run once
  after the merge.
- **Failure kind in every report** (field 6): the brief asks the delegate to report each
  failure as functional (a defect in the product or the check, with its cause) or timing
  (with the 1-minute load and a rerun). Host load explains a timing failure only.
- **`scripts/new-slice.sh`** (new): creates one git worktree per parallel slice
  (`<repo>-wt/<slice>`, branch `slice/<slice>`), symlinks installed dependency folders
  such as `node_modules` with `--link`, creates an ignored `.scratch/`, and warns when git
  would not ignore a link (a `name/` pattern does not match a symlink).
