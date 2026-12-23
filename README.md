# flaplog

[![CI](https://github.com/tarisoy/flaplog/actions/workflows/ci.yml/badge.svg)](https://github.com/tarisoy/flaplog/actions/workflows/ci.yml) [![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](https://github.com/tarisoy/flaplog/blob/main/LICENSE) ![Python 3.10–3.13](https://img.shields.io/badge/python-3.10%E2%80%933.13-blue)

**A red build should mean that something is broken.** flaplog tells you which failures come from the code and which come from luck, with evidence you can check and intervals that admit how little two runs prove.

- **[`flaplog scan owner/repo`](#look-at-any-repository-now):** which CI jobs of any GitHub repository are unreliable. Nothing to set up.
- **[The GitHub Action](#github-action):** which *tests* are flaky, and whether a pull request caused its own failures.
- **[`flaplog compare`](#tests-that-call-a-language-model):** did a test that is allowed to fail now fail more often? For language models and anything else random.

No service, no account: the history lives in your own repository.

> Status: early development (0.2). CLI and GitHub Action work and are tested. Feedback and real-world CI data are very welcome. See [docs/PROGRESS.md](https://github.com/tarisoy/flaplog/blob/main/docs/PROGRESS.md), and [ROADMAP.md](https://github.com/tarisoy/flaplog/blob/main/ROADMAP.md) for where this is going.

## Look at any repository now

```bash
flaplog scan owner/repo
```

When a job fails and somebody presses "Re-run jobs", GitHub keeps both results. The same commit failed and then passed: proof of a flake that is already recorded for every repository that uses GitHub Actions. `scan` reads it and lists the jobs, how often each flaked (with a 95% interval), the step that failed, and the time it cost.

Tried on a large JavaScript project in December 2026: 6,000 runs from 5 days, read in 4 minutes. In 61 runs (1.0%, 95% CI 0.8%–1.3%) a job failed and then passed on the same commit. Its first rows:

> | Job | Flaked in runs | 95% CI | Failed run time | Failing step |
> |---|---:|---:|---:|---|
> | Linux tests | 17 of 209 | 5.1%–12.6% | 1 h 17 min | `Set up job` (22×); `Test` |
> | Coverage | 16 of 179 | 5.6%–14.0% | 35 min | `Set up job` (20×) |

The failing step is the news: most of these runs broke before any test had started, so fixing tests would not have helped.

It is a lower bound: failures that nobody re-ran are not visible. Jobs that only report that others failed ("all checks passed?") are left out. Public repositories need no token, but GitHub allows only 60 requests an hour without one; set `FLAPLOG_TOKEN` to any token for more (`--max-runs 10000` takes about 100 requests, plus one per run that was run again).

## Quick start for tests

In GitHub Actions, add [one step](#github-action) after your tests. To try it on your own computer, run the tests twice on the same commit and compare:

```bash
pip install flaplog
pytest --junitxml=first.xml
pytest --junitxml=second.xml
flaplog ingest first.xml  --history history.jsonl --commit abc123 --run 1
flaplog ingest second.xml --history history.jsonl --commit abc123 --run 2
flaplog analyze history.jsonl
```

If `test_timeout` failed once and passed once, the report says:

> 2 tests, 1 flaky. Flaky tests failed in **1 of 2** recorded runs (50.0%, 95% CI 9.5%–90.5%).
>
> | Test | Verdict | Runs | Failures | Flake rate (95% CI) | Evidence |
> |---|---|---:|---:|---|---|
> | `tests.test_api::test_timeout` | flaky (proven) | 2 | 1 | 50.0% (9.5%–90.5%) | abc123: 1 pass, 1 fail |

The wide interval is the point: two runs prove that the test is flaky, but say little about how often.

## Why

Flaky tests are a maintainer tax: contributors see red CI on correct pull requests, reviewers re-run jobs, and real failures get ignored. Most tools rank tests by how often they flip between pass and fail. flaplog separates **proof** from **suspicion**:

| Verdict | Meaning |
|---|---|
| **flaky (proven)** | The same commit, in the same CI environment, both passed and failed in different runs. Same code, same setup, different result. |
| **flaky (suspected)** | One failure on a commit, never repeated there, with passes on the commits right before and after it — unless five or more tests did so together, which is a broken commit. |
| **no longer flaky** | Was flaky, but has passed so often since its last flake that it would have failed again by now (see below). |
| **failing** | The latest result in some environment is a failure — probably a real bug, not flakiness. |
| **no longer run** | Was flaky or failing, but is missing from the last ten runs or more: deleted or renamed. |
| **passing** | Everything else, including failures that were later fixed. |

Environments (OS, Python version, matrix job) are kept apart, so a test that only fails on Windows is reported as failing, not flaky.

For each flaky test, flaplog estimates the **flake rate** — how often it fails on code where it can pass — with a 95% Wilson interval, and reports in how many recorded runs a flaky test failed. Without re-runs, some failures stay unclear (two commits in a row failed: a bug or bad luck?). The rate is then a lower bound ("at least 20%"), without an interval. When five or more tests flake in the same run, the report points to that run: an outage is one problem, not fifty flaky tests.

A fixed test should not stay on the list for ever. flaplog takes a cautious estimate of the old flake rate (the lower end of its 95% interval) and drops the test once the clean streak since the last flake had less than a 5% chance at that rate. In simulations of 1,000 runs, 1–3.5% of tests that were still flaky were dropped too early; a test that flaked in 10% of runs needs about 40 clean runs, one at 2% about 260.

Two results under one name in a single run are not counted as proof, because they are usually two different tests. Retries reported by Maven Surefire or Gradle (`<flakyFailure>`) are, and so are repetitions by `pytest --count N` (pytest-repeat).

## GitHub Action

Add one step after your tests. It stores each run's results as a new file on a `flaplog-data` branch (so parallel matrix jobs never conflict; jobs with the same label keep their results side by side) and writes the report to the job summary.

```yaml
permissions:
  contents: write        # to push the history branch
  pull-requests: write   # only for comment: "true"

steps:
  - run: pytest --junitxml=reports/junit.xml
  - uses: tarisoy/flaplog@v0.2.0
    if: always()                       # record failures too
    with:
      junit: reports/*.xml
      env: ${{ matrix.os }}-py${{ matrix.python-version }}
      comment: "true"                  # on PRs: say which failures are known flaky
      # keep-runs: "1000"              # per environment; older runs are deleted
      # fail-on-flaky: "true"
      # fail-on-drop: "true"           # for tests that call a language model, see below
```

Runs of the default branch are recorded. On pull requests and other branches nothing is pushed (fork PRs can't, and unmerged code should not shape the history; set `record: "true"` to record anyway); the history is only read, and with `comment: "true"` flaplog posts a comment as soon as a test fails, one for each `env` and updated on every run, that separates **new failures** from **known flaky tests**:

> 1 test(s) failed in this run: 1 known flaky, 0 other.
> Every failure is a known flaky test, so this PR is probably not the cause. Re-run the job.
>
> | Test | Status | History |
> |---|---|---|
> | `tests.test_api::test_timeout` | known flaky (proven) | fails 33% of runs (95% CI 6%–79%) on code where it can pass |

All inputs are described in [`action.yml`](https://github.com/tarisoy/flaplog/blob/main/action.yml). The action needs Python 3.10+ on the runner (GitHub's own runners have it) and installs nothing.

Re-running a failed job is what turns a suspicion into proof: if the rerun of the same commit passes, the test is reported as proven flaky.

## Tests that call a language model

A test that asks a model a question will not pass every time, so "failed" says little. The useful question is whether it fails **more often than before** — after you changed the prompt, the model or the code. `flaplog compare` answers that from the history it already keeps:

```yaml
  - run: pip install pytest-repeat
  - run: pytest tests/llm --count 25 --junitxml=reports/llm.xml
    continue-on-error: true            # single failures are expected; flaplog decides
  - uses: tarisoy/flaplog@v0.2.0
    with:
      junit: reports/llm.xml
      env: my-model                    # results of different models are never mixed
      fail-on-drop: "true"             # or compare: "true" to report only
```

> This run against the 3 earlier runs: **the pass rate dropped**.
>
> | Test | Before | Now | Change in points (95% CI) | p | |
> |---|---:|---:|---:|---:|---|
> | **all 2 tests** | 92.0% | 66.0% | -26 (-40 to -13) | <0.001 | **dropped** |
> | `test_bot::test_answer[opening-hours]` [my-model] | 68/75 (91%) | 12/25 (48%) | -43 (-61 to -22) | <0.001 | **dropped** |
> | `test_bot::test_answer[refund]` [my-model] | 70/75 (93%) | 21/25 (84%) | -9 (-28 to +3) | 0.156 |  |

(simulated data.) `refund` went from 93% to 84% and is still not called a drop: with 25 answers, a difference like that is often just luck.

- **Baseline:** the newest 20 recorded runs of the same `env` (`--last` on the command line). With no history yet, the first run passes.
- **Method:** Fisher's exact test per test, and an exact stratified test for all tests together, which finds a small drop spread over many questions even if each is asked only once per run. If nothing changed and results are independent, the chance of any false alarm in a run is at most 5%.
- **Repeats:** `pytest --count N` (pytest-repeat) is recognised if every test in the report ran N times; `test_x[2-3]` alone could also be a test with two parameters. With other runners, write one report per repetition (`r1.xml`, `r2.xml`, ...); every result counts.
- **No result is not a pass:** with `fail-on-drop`, the step also fails if the tests wrote no report or were all skipped or not found (for example because the API key is missing).

It does not call a model or judge answers; your tests do that. If you want a fixed bar inside one run ("at least 8 of 10"), a plugin such as [sik-stochastic-tests](https://pypi.org/project/sik-stochastic-tests/) does that.

## Command line

```bash
pip install flaplog

# after each CI run (or rerun), append its JUnit XML results
flaplog ingest reports/*.xml --history history.jsonl \
  --commit "$GITHUB_SHA" --run "$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT" --env ubuntu-py3.12

# unreliable jobs of any repository, from its re-runs
flaplog scan owner/name --max-runs 5000

# report
flaplog analyze history.jsonl              # Markdown table
flaplog analyze history.jsonl --format json
flaplog analyze history.jsonl --fail-on-flaky   # exit 1 if any test is proven flaky and still is
flaplog compare --history history/ --current this-run.jsonl --fail-on-drop   # pass rates, see above
flaplog prune history/ --keep-runs 1000         # keep the newest runs per environment folder

# start with data: read JUnit XML artifacts from past GitHub Actions runs
FLAPLOG_TOKEN=... flaplog backfill --repo owner/name --out history/ --artifact 'junit' --max-runs 200
```

`backfill` reads runs of the default branch (`--branch` for another, `'*'` for all) but never of pull requests, uses each artifact's name as the environment label (or `--env`), counts the artifacts of re-run jobs as separate runs, skips expired artifacts and files it already wrote, and never sends the token to the storage host that artifact downloads redirect to.

Any test runner that writes JUnit XML works (pytest `--junitxml`, Maven Surefire, Jest with jest-junit, `go-junit-report`, ...).

## Known limits

- `scan` has been tried on fourteen large projects. In December 2026 we checked by hand the top finding of the five with the most flakes: all five jobs really failed and then passed on the same commit, but only two findings pointed to something the project could fix (a test that times out, a download that GitHub refused). The other three were machines that went away and a package server that did not answer. The action and the reports on single tests have been tried on this repository's own CI and on simulated data only.
- `analyze` holds the whole history in memory: a million results (500 runs of 2,000 tests) take about 10 seconds and 1 GB. For larger test suites set `keep-runs` lower.
- Tests that a report does not tell apart count as one. The reporter of Node.js, for example, writes no group or file names into the test's name.
- A test that passes and then fails for good on the same commit (a server went away, a certificate ran out) is reported as proven flaky: the commit is not the reason, but it may not be the test either.
- Flake rates above about 30% come out a little low (47% for 50% in simulations), because some commits then fail on every try.
- A bug that the very next commit fixed looks like a suspected flake if nobody re-ran the failed job.
- A test that fails only when others run before it is reported as flaky; flaplog does not look for the cause.
- "Five or more tests together" as the sign of a shared cause is a rule of thumb.
- `compare` treats results as independent. A hosted model that is better on some days than on others, or an outage, can look like a drop. Checking every run at 5% also means a false alarm now and then, and re-running until it passes defeats the check.
- `compare` has been tried on simulated data and with pytest-repeat, not yet on a real model's test suite.
- `scan` cannot tell a flake from an outside cause that was fixed between the two attempts (a server that was down, for example).
- The action, `scan` and `backfill` are for GitHub. The other commands work with any CI that writes JUnit XML.

## Name and similar tools

This project was called **flakestat** until 2026-12-20. It was renamed because an unrelated
project already uses that name on PyPI ([flakestat](https://pypi.org/project/flakestat/), a CLI that
reruns suites locally and scores pass/fail transitions).

Many tools rank tests by how often they flip. What flaplog adds is aimed at maintainers on GitHub:
the history lives in your own repository (a data branch, no service), verdicts separate
same-commit **proof** from suspicion, every rate comes with an interval, and pull requests get
a comment that says which failures are already known to be flaky.

## Contributing

See [CONTRIBUTING.md](https://github.com/tarisoy/flaplog/blob/main/CONTRIBUTING.md). Security issues: [SECURITY.md](https://github.com/tarisoy/flaplog/blob/main/SECURITY.md).

## License

MIT
