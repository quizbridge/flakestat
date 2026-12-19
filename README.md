# flakestat

Find the flaky tests in your CI history — with evidence and confidence intervals, not guesswork.

> Status: early development (v0.0.1). Works offline on JUnit XML reports; a GitHub Action that collects history automatically is next. See [docs/PROGRESS.md](docs/PROGRESS.md).

## Why

Flaky tests are a maintainer tax: contributors see red CI on correct pull requests, reviewers re-run jobs, and real failures get ignored. Most tools rank tests by how often they flip between pass and fail. flakestat separates **proof** from **suspicion**:

| Verdict | Meaning |
|---|---|
| **flaky (proven)** | The same commit, in the same CI environment, both passed and failed. Same code, same setup, different result. |
| **flaky (suspected)** | A failure on one commit with passes on the commits right before and after it, never repeated. |
| **failing** | The latest result in some environment is a failure — probably a real bug, not flakiness. |
| **passing** | Everything else, including failures that were later fixed. |

Environments (OS, Python version, matrix job) are kept apart, so a test that only fails on Windows is reported as failing, not flaky.

For each flaky test, flakestat estimates the **flake rate** — how often it fails on code where it can pass — with a 95% Wilson interval, and reports the **chance that a run with no real bug goes red** because of flaky tests: `1 − Π(1 − pᵢ)`, assuming independent flakes.

## Usage

```bash
pip install -e .

# after each CI run (or rerun), append its JUnit XML results
flakestat ingest reports/*.xml --history history.jsonl \
  --commit "$GITHUB_SHA" --run "$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT" --env ubuntu-py3.12

# report
flakestat analyze history.jsonl              # Markdown table
flakestat analyze history.jsonl --format json
flakestat analyze history.jsonl --fail-on-flaky   # exit 1 if any test is proven flaky
```

Any test runner that writes JUnit XML works (pytest `--junitxml`, Maven Surefire, Jest with jest-junit, `go-junit-report`, ...).

Example report:

| Test | Verdict | Runs | Failures | Flake rate (95% CI) | Evidence |
|---|---|---:|---:|---|---|
| `tests.test_api::test_timeout` | flaky (proven) | 2 | 1 | 50.0% (9.5%–90.5%) | abc123: 1 pass, 1 fail |

## License

MIT
