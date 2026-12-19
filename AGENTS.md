# AGENTS.md

Guidance for coding agents (Codex, Claude, ...) working in this repository.

## Setup and checks

```bash
pip install -e ".[test]"
pytest -q
```

Every change must keep `pytest -q` green. Add a failing test first when fixing a bug.

## Layout

- `src/flaplog/analysis.py` — classification and statistics (no I/O).
- `src/flaplog/junit.py` — JUnit XML reader.
- `src/flaplog/cli.py` — `ingest`, `analyze`, `prune`, `backfill` and `pr-comment` commands, Markdown report.
- `src/flaplog/backfill.py` — history from past GitHub Actions runs' JUnit artifacts.
- `src/flaplog/pr.py` — PR comment text and GitHub API upsert (stdlib `urllib`).
- `action.yml`, `scripts/record.sh` — the GitHub Action; `tests/test_action.py` runs the script against a local bare git repo.
- `tests/` — pytest suite; fixtures are hand-written, never copied from other projects.
- `docs/PROGRESS.md` — progress log and next steps; update it in every PR.

## Rules

- Runtime code uses the standard library only. `scipy` is a test-only dependency used to cross-check statistics.
- Statistical claims in the report must be backed by a test (e.g. Wilson interval vs scipy, simulated flake rates).
- Keep verdict definitions in README, `analysis.py` docstring and tests in sync.
- Work on a branch and open a pull request; the owner approves merges and releases.
