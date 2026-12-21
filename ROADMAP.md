# Where flaplog is going

**Purpose:** a red build should mean that something is broken.

When it does not, people press "re-run" without looking, and real bugs pass the same way. The problem grows: more code is written by AI agents that run the tests and believe the result, and more software contains a language model whose tests are never certain.

## What it has to be best at

1. **Never blaming luck for a real bug, or a person for luck.** Proof and suspicion are kept apart, every rate has an interval, and "not enough data" is an answer.
2. **Giving something useful in the first minute.** `flaplog scan` needs no setup; the action is one step.
3. **Leaving the data with its owner.** A branch in the repository, plain JSON lines, no service.

## How we know it works

- Maintainers fix or quarantine a test because of a flaplog report, and say so.
- A report never has to be taken back: every wrong verdict becomes a test.
- Projects keep the action switched on after a month.

Stars and downloads are not on this list.

## Next

1. The action in a few larger projects, and what their data shows about the rules of thumb (five tests together, the 5% levels).
2. An answer for coding agents: "is this failure mine?" as short, machine-readable output for one failing test.
3. Differences between days in `compare`: hosted models change, and results within one run are not independent.
4. GitLab CI: `scan` and the history branch.

## Not planned

A hosted dashboard, automatic re-running until it passes, or muting failures without a person deciding.
