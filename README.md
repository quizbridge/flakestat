# flaplog

[![CI](https://github.com/tarisoy/flaplog/actions/workflows/ci.yml/badge.svg)](https://github.com/tarisoy/flaplog/actions/workflows/ci.yml) [![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE) ![Python 3.10–3.13](https://img.shields.io/badge/python-3.10%E2%80%933.13-blue)

Find the flaky tests in your CI history — with evidence and confidence intervals, not guesswork.

> Status: early development (0.0.x). CLI and GitHub Action work and are tested; not on PyPI yet — install from GitHub. Feedback and real-world CI data are very welcome. See [docs/PROGRESS.md](docs/PROGRESS.md).

## Why

Flaky tests are a maintainer tax: contributors see red CI on correct pull requests, reviewers re-run jobs, and real failures get ignored. Most tools rank tests by how often they flip between pass and fail. flaplog separates **proof** from **suspicion**:

| Verdict | Meaning |
|---|---|
| **flaky (proven)** | The same commit, in the same CI environment, both passed and failed. Same code, same setup, different result. |
| **flaky (suspected)** | A failure on one commit with passes on the commits right before and after it, never repeated. |
| **failing** | The latest result in some environment is a failure — probably a real bug, not flakiness. |
| **passing** | Everything else, including failures that were later fixed. |

Environments (OS, Python version, matrix job) are kept apart, so a test that only fails on Windows is reported as failing, not flaky.

For each flaky test, flaplog estimates the **flake rate** — how often it fails on code where it can pass — with a 95% Wilson interval, and reports the **chance that a run with no real bug goes red** because of flaky tests: `1 − Π(1 − pᵢ)`, assuming independent flakes.

## GitHub Action

Add one step after your tests. It stores each run's results as a new file on a `flaplog-data` branch (so parallel matrix jobs never conflict) and writes the report to the job summary.

```yaml
permissions:
  contents: write        # to push the history branch
  pull-requests: write   # only for comment: "true"

steps:
  - run: pytest --junitxml=reports/junit.xml
  - uses: tarisoy/flaplog@main
    if: always()                       # record failures too
    with:
      junit: reports/*.xml
      env: ${{ matrix.os }}-py${{ matrix.python-version }}
      comment: "true"                  # on PRs: say which failures are known flaky
      # keep-runs: "1000"              # per environment; older runs are deleted
      # fail-on-flaky: "true"
```

On push events the run is recorded. On pull requests nothing is pushed (fork PRs can't, and unmerged code should not shape the history); the history is only read, and with `comment: "true"` flaplog posts one comment, updated on every run, that separates **new failures** from **known flaky tests**:

> 1 test(s) failed in this run: 1 known flaky, 0 other.
> Every failure is a known flaky test, so this PR is probably not the cause. Re-run the job.
>
> | Test | Status | History |
> |---|---|---|
> | `tests.test_api::test_timeout` | known flaky (proven) | fails 33% of runs (95% CI 6%–79%) on code where it can pass |

Re-running a failed job is what turns a suspicion into proof: if the rerun of the same commit passes, the test is reported as proven flaky.

## Command line

```bash
pip install git+https://github.com/tarisoy/flaplog

# after each CI run (or rerun), append its JUnit XML results
flaplog ingest reports/*.xml --history history.jsonl \
  --commit "$GITHUB_SHA" --run "$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT" --env ubuntu-py3.12

# report
flaplog analyze history.jsonl              # Markdown table
flaplog analyze history.jsonl --format json
flaplog analyze history.jsonl --fail-on-flaky   # exit 1 if any test is proven flaky
flaplog prune history/ --keep-runs 1000         # keep the newest runs per environment folder

# start with data: read JUnit XML artifacts from past GitHub Actions runs
FLAPLOG_TOKEN=... flaplog backfill --repo owner/name --out history/ --artifact 'junit' --max-runs 200
```

`backfill` uses each artifact's name as the environment label (or `--env`), skips expired artifacts and files it already wrote, and never sends the token to the storage host that artifact downloads redirect to.

Any test runner that writes JUnit XML works (pytest `--junitxml`, Maven Surefire, Jest with jest-junit, `go-junit-report`, ...).

Example report:

| Test | Verdict | Runs | Failures | Flake rate (95% CI) | Evidence |
|---|---|---:|---:|---|---|
| `tests.test_api::test_timeout` | flaky (proven) | 2 | 1 | 50.0% (9.5%–90.5%) | abc123: 1 pass, 1 fail |

## Name and similar tools

This project was called **flakestat** until 2026-12-20. It was renamed because an unrelated
project already uses that name on PyPI ([flakestat](https://pypi.org/project/flakestat/), a CLI that
reruns suites locally and scores pass/fail transitions).

Many tools rank tests by how often they flip. What flaplog adds is aimed at maintainers on GitHub:
the history lives in your own repository (a data branch, no service), verdicts separate
same-commit **proof** from suspicion, every rate comes with an interval, and pull requests get
one comment that says which failures are already known to be flaky.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Security issues: [SECURITY.md](SECURITY.md).

## License

MIT
