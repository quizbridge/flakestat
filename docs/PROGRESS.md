# Progress log

Working notes so any session can pick up where the last one stopped. Newest first.

## Working agreement

- The repository owner directs the project and approves; an AI coding agent (Claude) does the implementation.
- Repository starts **private**; the owner makes it public when v0.1 is ready.
- Feature work happens on branches. Merging to `main`, releases, PyPI and replies to issues need the owner's yes.

## 2026-12-19 — History pruning (branch `prune-history`)

Done:
- `flakestat prune DIR --keep-runs N`: keeps the newest N run files per environment folder (numeric-aware order).
- Action input `keep-runs` (default 1000, "0" keeps everything); deletions are committed together with the new run.
- 25 tests.

## 2026-12-19 — PR comments (branch `pr-comment`)

Done:
- Action inputs `record` (auto: record on non-PR events) and `comment`. On pull requests the history is read, nothing is pushed, and one marker-tagged comment is created or updated.
- `flakestat pr-comment`: compares this run's failures with the history from before the PR — new failure / already failing / known flaky (with rate and 95% CI) — new failures listed first.
- Comment errors (e.g. missing pull-requests: write) only warn.
- Tests: wording and ordering, comment update vs create with paging, full PR run of the script against a fake GitHub API (nothing pushed, comment posted). 22 tests.
- Our CI comments from the py3.12 job only, so matrix jobs don't race on the comment.
- Dogfooding caught a real bug on the first PR run: the action tests inherited the runner's `GITHUB_EVENT_NAME=pull_request` and stopped recording (and flakestat's own comment correctly called the 4 failures "new"). Tests now start from an environment without `GITHUB_*` / `RUNNER_*` / `FS_*`; regression test added. 23 tests.

## 2026-12-19 — GitHub Action (branch `github-action`)

Done:
- `action.yml` (composite) + `scripts/record.sh`: ingest JUnit results, push one file per run and job to `history/<env>/<run>-<attempt>.jsonl` on the `flakestat-data` branch, report to the job summary, optional `fail-on-flaky`. Lost push races are retried from a fresh clone (5 attempts).
- `flakestat analyze` accepts several files and directories (numeric-aware file order).
- Tests run the script against a local bare repo: branch creation, rerun → proven flaky, `fail-on-flaky`, label sanitising, 4 parallel jobs pushing at once, no reports. 15 tests.
- Dogfooding: our CI records its own results with `uses: ./` on push.

Known gaps:
- Needs `contents: write` to record.

## 2026-12-19 — v0.0.1 core

Why this project: Codex for Open Source supports maintainer workflows (PR review, triage, release, CI). Flaky tests make correct PRs look broken and waste reviewer time; a tool that maintainers adopt in their CI is maintainer automation by definition and shows up as dependents of other projects. Existing tools mostly rank by flip rate (e.g. `flaky-tests-detection`) or use LLMs to classify logs; flakestat's angle is statistical evidence: proof via same-commit reruns, intervals, and a red-build probability.

Done:
- History model: JSON Lines records `{test, commit, run, env, outcome}`.
- Verdicts: proven_flaky / suspected_flaky / failing / passing, environments kept apart.
- Flake rate on code where the test can pass, 95% Wilson interval (checked against scipy), red-build probability `1 − Π(1 − pᵢ)`.
- JUnit XML ingest, `analyze` with Markdown / JSON output and `--fail-on-flaky`.
- 11 tests, incl. a 3000-run simulation recovering a 10% flake rate.

Next:
1. Fetch history from past GitHub Actions runs (JUnit artifacts) to bootstrap.
2. Try on real open-source projects' CI data; report findings to them as issues (with the owner's approval).
3. Make the repository public; first release to PyPI.
