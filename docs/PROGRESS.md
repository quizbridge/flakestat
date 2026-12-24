# Progress log

Working notes so any session can pick up where the last one stopped. Newest first.

## Working agreement

- The repository owner directs the project and approves; an AI coding agent (Claude) does the implementation.
- Repository starts **private**; the owner makes it public when v0.1 is ready.
- Feature work happens on branches. Merging to `main`, releases, PyPI and replies to issues need the owner's yes.

## 2026-12-24 — 0.3.0 (branch `release-0.3.0`)

- Version, changelog and README for 0.3.0; no change to the code. Not 0.2.1, because the JSON changed and a verdict was added.

## 2026-12-23 — audit in four roles (branch `audit-findings`)

A README user, a statistician, a CI with many jobs and an attacker went through the program: 23 findings, 22 fixed (see CHANGELOG).

- Not fixed: a data branch whose `history` is a file gives the message about permissions.
- Measured again: 20 jobs that push at the same moment (each push takes 1 s): before, 2 to 5 jobs failed; now none, and all results are on the branch.

## 2026-12-22 — whole program tried again (branch `audit-0.2.1`)

- Read 321 XML files from 260 public repositories (found with GitHub's code search; not kept here): 10,740 results. Counts of tests and failures agree with a plain count of the tags in every file. 10 files are refused, each is not XML (a comment with `--`, two declarations, cut off).
- Faults found and fixed, each with a test that failed first: see CHANGELOG, "Unreleased". `tests/test_odd_input.py`; the tests now run on Windows too.
- Other languages: 60 test names in each of 40 languages go through `ingest`, `analyze` and `pr-comment` unchanged. Labels of jobs did not: see CHANGELOG. All output is in English.
- Simulations: no change, 600 comparisons each of 1, 5 and 30 tests: a drop was reported in 1.3–2.2%. 2,000 real breakages that stayed until a fix: none called flaky.
- A million results (500 runs of 2,000 tests): `analyze` takes 9 s and 1 GB of memory. Known gap: every job reads the history of all environments, so many large matrix jobs times 1,000 kept runs can outgrow a runner.
- Known gap: tests with one name in different files or groups count as one test when the report does not tell them apart (Node.js writes `classname="test"` for all).

## 2026-12-22 — Are the findings of `scan` useful? (branch `scan-findings`)

Ten projects, the newest 2,000 completed runs of each. 59 of 20,000 runs had a job that failed and then passed; two projects had none.
Checked by hand, from the log of the newest failed attempt: the first row of the five projects with the most flakes (rule set before looking).

| Project | First row | What the log says | Can the project act on it? |
|---|---|---|---|
| vitejs/vite | Build&Test: node-26, windows-latest (8 of 340) | one hot-reload test times out waiting for console output | yes |
| nodejs/node | coverage-linux-without-intl (4 of 66) | GitHub answers 429 when the job downloads an action from the repository itself | yes |
| apache/airflow | Provider distributions tests (2 of 125) | the rented machine was taken away; our "failing step" names the tests, which misleads | no |
| numpy/numpy | OpenSUSE Netlib BLAS/LAPACK (2 of 67) | the package server had no packages | hardly |
| python/cpython | macos-26-intel (2 of 341) | the machine lost contact with GitHub | no |

- True in the narrow sense: 5 of 5. Useful: 2 of 5.
- In both "machine" cases GitHub's own note on the job names the cause, and `scan` does not show it. That is the most promising next step.
- jupyterlab's first row (`all-green`, 3 of 57) only waits for other checks; the filter for such jobs misses it.

## 2026-12-22 — 0.2.0 (branch `release-0.2.0`)

- Version, changelog and README for 0.2.0; no change to the code.

## 2026-12-22 — Scan any repository (branch `scan`)

- Purpose written down in `ROADMAP.md`; `scan` follows from "something useful in the first minute".
- `scan.py`: runs with `run_attempt > 1`, all attempts of their jobs (`filter=all`); a job that failed and later passed in the same run is a flake (same commit). Continues past GitHub's limit of 1000 listed runs with `created=<=`.
- Tried on large public projects from GitHub Actions (read only). What that changed: jobs that only report other failures were listed as flaky; 500 runs covered less than a day in the busiest projects; both fixed. With 6,000 runs each, GitHub answered "502 Bad Gateway" for three of six projects: such answers are now tried again.
- Trying again was not enough: GitHub cannot list 100 jobs at once when they have many steps, and some answers end halfway. Smaller pages work, so `scan` falls back to 30 and then 10 jobs per page; runs that still cannot be read are left out and counted in the report.
- What it found (December 2026), flaked runs of the newest completed runs: 61 of 6,000 (mostly in `Set up job`), 45 of 4,000 (failed attempts: 15 h 35 min within 4 days), 30 of 4,321, 9 of 4,000, 2 of 4,000 and 1 of 6,000. Where almost nothing is run again, `scan` sees almost nothing: how much it shows depends on how a project works.
- It is slow where runs have hundreds of jobs: up to 20 minutes for 63 re-run runs of one project.
- `backfill-check.yml` also scans this repository, against the real API.
- Known gaps: jobs, not tests; an outside cause fixed between two attempts looks like a flake; jobs with the same name in one run are skipped; a few jobs that only report other failures are still listed.

## 2026-12-22 — Pass rates for LLM tests (branch `pass-rates`)

- 0.1.0 is released (PyPI, GitHub).
- `compare.py`: Fisher's exact test per (env, test); exact stratified test over all of them (convolution of hypergeometric distributions); Newcombe interval per test, for all tests Newcombe's interval on the weighted rates with their effective sample sizes (since 2026-12-23; before, Sato's, which was far too narrow for one answer per test); 5% split between "all together" and "any single test" (Holm). Checked against scipy's `fisher_exact`, by hand, and by simulation (false alarms 1.5–2.3%, coverage of the overall interval 93–97% for 1 to 100 tests with 1 to 25 answers).
- `junit.py`: pytest-repeat ids (format read from its source) become `"sample": i` of one test, only when all numbers 1..N are present.
- `record.sh`: with `fail-on-drop`, no report, no readable history or nothing to compare is a failure.
- Known gaps: no model of day-to-day variation between runs (results within a run are treated as independent); not tried on a real LLM suite.

## 2026-12-22 — Ready for 0.1.0 (branch `release-0.1.0`)

- PyPI pending publisher registered by the owner's account `tarisoy` (workflow `release.yml`, environment `pypi`). CI job `package` builds, checks and installs the wheel. `release.yml` stops when the tag and the package version differ.
- The first macOS CI run was cancelled by GitHub ("not acquired by Runner", capacity), not by our code.
- Next: owner approves tag `v0.1.0`; the README already uses `tarisoy/flaplog@v0.1.0`, so merge and tag together.

## 2026-12-21 — Honest evidence (branch `honest-evidence`)

Method: look for ways the report can claim something that is not true, reproduce each, fix with a test. See CHANGELOG for the list.

- `analysis.py`: one outcome per test, run and attempt; `_recovered()` (rule checked by simulation in `test_still_flaky_tests_are_rarely_called_fixed`); `TOGETHER = 5` for shared causes; `flaky_runs()` counts runs instead of multiplying rates. `red_build_probability()` stays in the JSON output.
- `record.sh`: runs flaplog from the action's files (no pip), bash 3.2 compatible, token passed through `GIT_CONFIG_*` instead of the command line, `GITHUB_SERVER_URL` respected. CI job `action` runs it on macOS and Windows.
- 46 tests.

Known gaps:
- Which API order GitHub uses for artifacts of re-run jobs is not relied on (sorted by id), but the case has only been tested against a fake API.
- `TOGETHER` is a rule of thumb; needs real CI data from a larger project.

## 2026-12-20 — renamed to flaplog (branch `rename-to-flaplog`)

- `flakestat` is taken on PyPI by an unrelated project with the same purpose (rowhitswami/flakestat). Searched alternatives: `flaketrail`, `flakeledger`, `flakecourt`, `testwitness`, `flipwitness` all exist on GitHub as flaky-test or test-evidence projects; `flaplog` had no GitHub repository and no PyPI project (checked 2026-12-20).
- Renamed package `flakestat` → `flaplog`, CLI command, action, env var `FLAKESTAT_TOKEN` → `FLAPLOG_TOKEN`, data branch default `flakestat-data` → `flaplog-data`, PR comment marker. README gets a "Name and similar tools" section. Older entries below keep the old name.
- The old `flakestat-data` branch in this repository is left in place (only this repo's own CI history).

## 2026-12-20 — account renamed to `tarisoy`

- Owner renamed the GitHub account from `quizbridge` to `tarisoy`; the project now lives at `tarisoy/flakestat`. Old URLs redirect, but the old name is free for others to take, so all links were updated: README (badge, `uses: tarisoy/flakestat@main`, install line), CONTRIBUTING, SECURITY, `project.urls`, and the release workflow comment.

## 2026-12-20 — Open-source readiness (branch `oss-readiness`)

- Repository is public. Added CONTRIBUTING, SECURITY, CHANGELOG, issue and PR templates, Dependabot (actions + pip), README badges and install-from-GitHub instructions.
- `release.yml`: builds sdist + wheel and publishes to PyPI with trusted publishing, only when a `v*` tag is pushed. Not run yet: needs the owner to register the project on PyPI (pending publisher) and approve the first tag.
- Owner to set in repository settings: description, topics, private vulnerability reporting.

## 2026-12-19 — Backfill hardening and real-API check (branch `upload-junit`)

Done:
- CI uploads `junit-py<version>` artifacts (30 days), so our own history can be backfilled.
- Tried `backfill` from the agent's sandbox against the real API: run listing, auth and the artifact redirect worked; the download itself was blocked by the sandbox's network rules (Azure blob host), and the command crashed with a traceback. Now: per-artifact download/parse errors are collected, reported as warnings, the rest is still written, exit code 1; an unreachable API is a one-line error.
- New workflow `backfill-check.yml`: on push, runs `flakestat backfill` on this repository's own artifacts inside GitHub Actions (where the storage host is reachable) and fails unless history was written and analysed.
- 29 tests.

## 2026-12-19 — Backfill from past runs (branch `backfill`)

Done:
- `flakestat backfill --repo o/r --out DIR`: lists completed runs (optionally per workflow / branch, up to `--max-runs`), downloads artifacts whose name matches `--artifact` (default `junit|test`), reads every `.xml` inside, writes `DIR/<env>/<run>-<attempt>.jsonl` (same layout as the action, so the result can be pushed to the data branch). Expired artifacts and existing files are skipped.
- The token is sent with `add_unredirected_header`, so it is not forwarded when artifact downloads redirect to blob storage (test checks this).
- Tests use a fake GitHub API with a 302 redirect. 27 tests.

Known gaps:
- Uses the run's latest `run_attempt` for all its artifacts: the artifacts API does not say which attempt uploaded an artifact, so reruns inside one run are not told apart. Separate runs of the same commit still prove flakiness.
- (Real-API check: see `backfill-check.yml`.)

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
1. Run backfill on a real public project with JUnit artifacts (needs a token / network the agent sandbox does not have).
2. Try on real open-source projects' CI data; report findings to them as issues (with the owner's approval).
3. Make the repository public; first release to PyPI.
