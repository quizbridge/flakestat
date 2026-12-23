#!/usr/bin/env bash
# Body of the flaplog GitHub Action. Inputs come from action.yml as FS_* variables.
#   1. read this run's JUnit results
#   2. fetch the history from the data branch
#   3. record: add this run as a new file and push it (default branch only, unless told otherwise)
#   4. report to the job summary; on pull requests optionally comment which failures are known flaky
# Keep to bash 3.2 (macOS runners): no globstar, no expansion of empty arrays.
set -euo pipefail

# flaplog needs nothing but Python, so run it from the action's own files instead of installing it
python=""
for candidate in python3 python; do  # on Windows, python3 can be a stub that only opens the store
  if "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 10))' >/dev/null 2>&1; then
    python="$candidate"
    break
  fi
done
if [ -z "$python" ]; then
  echo "::error::flaplog: needs Python 3.10 or newer (add actions/setup-python before this step)"
  exit 1
fi
src="$(cd "$(dirname "${BASH_SOURCE[0]}")/../src" && pwd)"
flaplog() { PYTHONPATH="$src" "$python" -m flaplog.cli "$@"; }

run="${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}"
label="${FS_ENV:-default}"
safe_label=$(PYTHONPATH="$src" "$python" -c 'import sys; from flaplog.backfill import safe; sys.stdout.write(safe(sys.argv[1]))' "$label")
remote="${FS_REMOTE:-${GITHUB_SERVER_URL:-https://github.com}/${GITHUB_REPOSITORY}.git}"
work="${RUNNER_TEMP}/flaplog-data"
current="${RUNNER_TEMP}/flaplog-current.jsonl"
push_log="${RUNNER_TEMP}/flaplog-push.log"
event="${GITHUB_EVENT_NAME:-push}"
if [ -n "${FS_TOKEN:-}" ]; then
  # through the environment, so the token does not show up in the process list
  export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=http.extraheader
  GIT_CONFIG_VALUE_0="AUTHORIZATION: basic $(printf 'x-access-token:%s' "$FS_TOKEN" | base64 | tr -d '\n')"
  export GIT_CONFIG_VALUE_0
fi

case "${FS_RECORD:-auto}" in
  true) record=true ;;
  false) record=false ;;
  # Unmerged code should not shape the history: a test that is broken for a while on a feature
  # branch would look like a flake between two passes on main. Pull requests often cannot push anyway.
  *) if [[ "$event" == pull_request* ]]; then record=false
     elif [ -n "${FS_DEFAULT_BRANCH:-}" ] && [ "${GITHUB_REF_NAME:-}" != "$FS_DEFAULT_BRANCH" ]; then record=false
     else record=true; fi ;;
esac

rm -f "$current"
set -f  # split the patterns into words, but let flaplog expand them
# shellcheck disable=SC2086
if ! flaplog ingest $FS_JUNIT --history "$current" --commit "$GITHUB_SHA" --run "$run" --env="${FS_ENV:-}"; then
  if [ "${FS_FAIL_ON_DROP:-false}" = "true" ]; then  # e.g. the test process crashed: not a pass
    echo "::error::flaplog: no JUnit files match '$FS_JUNIT', so pass rates cannot be compared"
    exit 1
  fi
  echo "::warning::flaplog: no JUnit files match '$FS_JUNIT'"
  exit 0
fi
set +f

fetch() {
  rm -rf "$work"
  local status=0
  git ls-remote --exit-code "$remote" "refs/heads/$FS_BRANCH" >/dev/null || status=$?
  if [ "$status" -eq 0 ]; then
    git clone --quiet --depth 1 --branch "$FS_BRANCH" "$remote" "$work" || return 1
  elif [ "$status" -eq 2 ]; then  # the branch does not exist yet
    git init --quiet "$work"
    git -C "$work" checkout --quiet --orphan "$FS_BRANCH"
  else  # network or permission problem: do not mistake it for "no history"
    return 1
  fi
  mkdir -p "$work/history"
}

if [ "$record" = true ]; then
  # One new file per run and job, so parallel matrix jobs never edit the same file.
  # If a push loses a race, start again from the branch as it is now.
  attempt=0
  races=0
  while :; do
    if fetch; then
      out="$work/history/$safe_label/$run.jsonl"
      mkdir -p "$(dirname "$out")"
      n=1
      while [ -e "$out" ] && ! cmp -s "$current" "$out"; do  # another job of this run has the same label
        n=$((n + 1))
        out="$work/history/$safe_label/$run-$n.jsonl"
      done
      cp "$current" "$out"
      if [ -n "${FS_KEEP_RUNS:-}" ] && [ "$FS_KEEP_RUNS" != "0" ]; then
        flaplog prune "$work/history" --keep-runs "$FS_KEEP_RUNS" > /dev/null
      fi
      git -C "$work" add -A history
      if git -C "$work" diff --cached --quiet; then break; fi  # that job had the same results
      git -C "$work" -c user.name="github-actions[bot]" \
        -c user.email="41898282+github-actions[bot]@users.noreply.github.com" \
        commit --quiet -m "flaplog: record run $run ($label)"
      if LC_ALL=C git -C "$work" push --quiet "$remote" "HEAD:refs/heads/$FS_BRANCH" 2> "$push_log"; then
        break
      fi
      cat "$push_log" >&2
      # Another job was faster. Wait for a random time, or the jobs would meet again and again.
      if grep -qE 'fetch first|non-fast-forward|cannot lock ref|incorrect old value|failed to update ref' "$push_log"; then
        races=$((races + 1))
        if [ "$races" -eq 25 ]; then
          echo "::warning::flaplog: this run is not recorded, because other jobs kept updating branch $FS_BRANCH at the same moment"
          break
        fi
        sleep $((RANDOM % (races < 8 ? races + 1 : 9)))
        continue
      fi
    fi
    attempt=$((attempt + 1))
    if [ "$attempt" -eq 5 ]; then
      echo "::error::flaplog: could not update branch $FS_BRANCH (needs contents: write)"
      exit 1
    fi
    sleep $((attempt * 2))
  done
  sources=("$work/history")
else
  if ! fetch; then
    if [ "${FS_FAIL_ON_DROP:-false}" = "true" ]; then
      echo "::error::flaplog: could not read the history on branch $FS_BRANCH, so pass rates cannot be compared"
      exit 1
    fi
    echo "::warning::flaplog: could not read the history on branch $FS_BRANCH, so no report"
    exit 0
  fi
  sources=("$work/history" "$current")
fi

report="${RUNNER_TEMP}/flaplog-report.md"
comment_compare=""
dropped=false
: > "$report"
if [ "${FS_COMPARE:-false}" = "true" ] || [ "${FS_FAIL_ON_DROP:-false}" = "true" ]; then
  comment_compare="--compare"
  # the run itself is left out of the history it is compared with
  flaplog compare --history "$work/history" --current "$current" --fail-on-drop > "$report" || dropped=true
  echo >> "$report"
fi
flaplog analyze "${sources[@]}" >> "$report"
if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
  cat "$report" >> "$GITHUB_STEP_SUMMARY"
fi
echo "report=$report" >> "${GITHUB_OUTPUT:-/dev/null}"

if [ "${FS_COMMENT:-false}" = "true" ] && [[ "$event" == pull_request* ]]; then
  # history only (not this run), so a failure here is compared with what happened before the PR
  # shellcheck disable=SC2086
  if ! FLAPLOG_TOKEN="${FS_TOKEN:-}" flaplog pr-comment --history "$work/history" --current "$current" --post $comment_compare \
      > "${RUNNER_TEMP}/flaplog-comment.md"; then
    echo "::warning::flaplog: could not post the PR comment (needs pull-requests: write)"
  fi
fi

if [ "${FS_FAIL_ON_DROP:-false}" = "true" ] && [ "$dropped" = true ]; then
  echo "::error::flaplog: pass rates dropped, or no result could be compared with the history (see the job summary)"
  exit 1
fi

if [ "${FS_FAIL_ON_FLAKY:-false}" = "true" ]; then
  if ! flaplog analyze "${sources[@]}" --fail-on-flaky > /dev/null; then
    echo "::error::flaplog: there are flaky tests (see the job summary)"
    exit 1
  fi
fi
