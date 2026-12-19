# Progress log

Working notes so any session can pick up where the last one stopped. Newest first.

## Working agreement

- The repository owner directs the project and approves; an AI coding agent (Claude) does the implementation.
- Repository starts **private**; the owner makes it public when v0.1 is ready.
- Feature work happens on branches. Merging to `main`, releases, PyPI and replies to issues need the owner's yes.

## 2026-12-19 — GitHub Action (branch `github-action`)

Done:
- `action.yml` (composite) + `scripts/record.sh`: ingest JUnit results, push one file per run and job to `history/<env>/<run>-<attempt>.jsonl` on the `flakestat-data` branch, report to the job summary, optional `fail-on-flaky`. Lost push races are retried from a fresh clone (5 attempts).
- `flakestat analyze` accepts several files and directories (numeric-aware file order).
- Tests run the script against a local bare repo: branch creation, rerun → proven flaky, `fail-on-flaky`, label sanitising, 4 parallel jobs pushing at once, no reports. 15 tests.
- Dogfooding: our CI records its own results with `uses: ./` on push.

Known gaps:
- No PR comment yet (job summary only). History grows forever (no pruning). Needs `contents: write`; forks' PRs can't push, so the action records only on push events in our own CI.

## 2026-12-19 — v0.0.1 core

Why this project: Codex for Open Source supports maintainer workflows (PR review, triage, release, CI). Flaky tests make correct PRs look broken and waste reviewer time; a tool that maintainers adopt in their CI is maintainer automation by definition and shows up as dependents of other projects. Existing tools mostly rank by flip rate (e.g. `flaky-tests-detection`) or use LLMs to classify logs; flakestat's angle is statistical evidence: proof via same-commit reruns, intervals, and a red-build probability.

Done:
- History model: JSON Lines records `{test, commit, run, env, outcome}`.
- Verdicts: proven_flaky / suspected_flaky / failing / passing, environments kept apart.
- Flake rate on code where the test can pass, 95% Wilson interval (checked against scipy), red-build probability `1 − Π(1 − pᵢ)`.
- JUnit XML ingest, `analyze` with Markdown / JSON output and `--fail-on-flaky`.
- 11 tests, incl. a 3000-run simulation recovering a 10% flake rate.

Next:
1. PR comment with the report; history pruning.
2. Fetch history from past GitHub Actions runs (JUnit artifacts) to bootstrap.
3. Try on real open-source projects' CI data; report findings to them as issues (with the owner's approval).
4. Make the repository public; first release to PyPI.
