# Changelog

All notable changes are listed here. The project follows [Semantic Versioning](https://semver.org/).

## Unreleased

- Added: `flaplog scan owner/repo` finds unreliable CI jobs of any GitHub repository from its re-runs, without setting anything up.
- Added: `flaplog compare` and the action inputs `compare` and `fail-on-drop`: did pass rates drop compared with earlier runs? For tests that are not expected to pass every time, such as calls to a language model.
- Added: repetitions by pytest-repeat (`test_x[3-10]`) are recorded as results of one test instead of as ten tests.

## 0.1.0

First release on PyPI.

- Fixed: two tests with the same name in one run were reported as "proven flaky".
- Fixed: a test stayed flaky for ever after it was fixed (and kept `fail-on-flaky` red). New verdict: no longer flaky.
- Fixed: a commit that broke many tests made all of them "suspected flaky"; an outage made the red-build estimate jump to ~100%. The report now counts the runs in which flaky tests failed and names runs where many failed together.
- Fixed: `backfill` ignored the artifacts of re-run jobs (the best evidence) and mixed in pull request runs.
- Fixed: failing tests on feature branches were recorded; the action now records the default branch only.
- Fixed: PR comments broke on test names with `|` or backticks and failed above 65,536 characters; a network error looked like an empty history; an unreadable XML file stopped the action.
- Added: retries reported by Maven Surefire / Gradle count as proof; the action works on macOS and Windows runners and no longer runs pip; no PR comment while everything passes.
- Renamed from `flakestat` to `flaplog` (package, command, action, `FLAPLOG_TOKEN`, data branch `flaplog-data`), because `flakestat` is taken on PyPI by an unrelated project. Workflows using `tarisoy/flakestat@main` should switch to `tarisoy/flaplog@v0.1.0`.

See [docs/PROGRESS.md](docs/PROGRESS.md) for details and known gaps.

- Verdicts: proven / suspected flaky, failing, passing; environments kept apart.
- Flake rate with 95% Wilson interval; red-build probability.
- CLI: ingest, analyze, prune, backfill, pr-comment.
- GitHub Action: history on a data branch, job summary, PR comment, pruning.
