# Changelog

All notable changes are listed here. The project follows [Semantic Versioning](https://semver.org/) once it reaches 0.1.0.

## Unreleased

- Renamed from `flakestat` to `flaplog` (package, command, action, `FLAPLOG_TOKEN`, data branch `flaplog-data`), because `flakestat` is taken on PyPI by an unrelated project. Workflows using `tarisoy/flakestat@main` should switch to `tarisoy/flaplog@main`.

First public development version. See [docs/PROGRESS.md](docs/PROGRESS.md) for details and known gaps.

- Verdicts: proven / suspected flaky, failing, passing; environments kept apart.
- Flake rate with 95% Wilson interval; red-build probability.
- CLI: ingest, analyze, prune, backfill, pr-comment.
- GitHub Action: history on a data branch, job summary, PR comment, pruning.
