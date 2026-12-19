#!/usr/bin/env bash
# Body of the flakestat GitHub Action. Inputs come from action.yml as FS_* variables.
#   1. read this run's JUnit results
#   2. fetch the history from the data branch
#   3. record: add this run as a new file and push it (push events by default)
#   4. report to the job summary; on pull requests optionally comment which failures are known flaky
set -euo pipefail
shopt -s globstar nullglob

# shellcheck disable=SC2206  # word splitting + glob expansion of the pattern is intended
files=( $FS_JUNIT )
if [ ${#files[@]} -eq 0 ]; then
  echo "::warning::flakestat: no JUnit files match '$FS_JUNIT'"
  exit 0
fi

run="${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}"
label="${FS_ENV:-default}"
safe_label=$(printf '%s' "$label" | tr -c 'A-Za-z0-9._-' '_')
remote="${FS_REMOTE:-https://github.com/${GITHUB_REPOSITORY}.git}"
work="${RUNNER_TEMP}/flakestat-data"
current="${RUNNER_TEMP}/flakestat-current.jsonl"
event="${GITHUB_EVENT_NAME:-push}"
auth=()
if [ -n "${FS_TOKEN:-}" ]; then
  auth=(-c "http.extraheader=AUTHORIZATION: basic $(printf 'x-access-token:%s' "$FS_TOKEN" | base64 | tr -d '\n')")
fi

case "${FS_RECORD:-auto}" in
  true) record=true ;;
  false) record=false ;;
  # pull requests (often from forks) cannot push, and unmerged code should not shape the history
  *) if [[ "$event" == pull_request* ]]; then record=false; else record=true; fi ;;
esac

rm -f "$current"
flakestat ingest "${files[@]}" --history "$current" --commit "$GITHUB_SHA" --run "$run" --env "$FS_ENV"

fetch() {
  rm -rf "$work"
  if git "${auth[@]}" ls-remote --exit-code --heads "$remote" "$FS_BRANCH" >/dev/null 2>&1; then
    git "${auth[@]}" clone --quiet --depth 1 --branch "$FS_BRANCH" "$remote" "$work"
  else
    git init --quiet "$work"
    git -C "$work" checkout --quiet --orphan "$FS_BRANCH"
  fi
  mkdir -p "$work/history"
}

if [ "$record" = true ]; then
  # One new file per run and job, so parallel matrix jobs never edit the same file.
  # If a push loses a race, start again from the branch as it is now.
  for attempt in 1 2 3 4 5; do
    fetch
    out="$work/history/$safe_label/$run.jsonl"
    mkdir -p "$(dirname "$out")"
    cp "$current" "$out"
    if [ -n "${FS_KEEP_RUNS:-}" ] && [ "$FS_KEEP_RUNS" != "0" ]; then
      flakestat prune "$work/history" --keep-runs "$FS_KEEP_RUNS" > /dev/null
    fi
    git -C "$work" add -A history
    git -C "$work" -c user.name="github-actions[bot]" \
      -c user.email="41898282+github-actions[bot]@users.noreply.github.com" \
      commit --quiet -m "flakestat: record run $run ($label)"
    if git -C "$work" "${auth[@]}" push --quiet "$remote" "HEAD:refs/heads/$FS_BRANCH"; then
      break
    fi
    if [ "$attempt" -eq 5 ]; then
      echo "::error::flakestat: could not push to branch $FS_BRANCH"
      exit 1
    fi
    sleep $((attempt * 2))
  done
  sources=("$work/history")
else
  fetch
  sources=("$work/history" "$current")
fi

report="${RUNNER_TEMP}/flakestat-report.md"
flakestat analyze "${sources[@]}" > "$report"
if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
  cat "$report" >> "$GITHUB_STEP_SUMMARY"
fi
echo "report=$report" >> "${GITHUB_OUTPUT:-/dev/null}"

if [ "${FS_COMMENT:-false}" = "true" ] && [[ "$event" == pull_request* ]]; then
  # history only (not this run), so a failure here is compared with what happened before the PR
  if ! FLAKESTAT_TOKEN="$FS_TOKEN" flakestat pr-comment --history "$work/history" --current "$current" --post \
      > "${RUNNER_TEMP}/flakestat-comment.md"; then
    echo "::warning::flakestat: could not post the PR comment (needs pull-requests: write)"
  fi
fi

if [ "$FS_FAIL_ON_FLAKY" = "true" ]; then
  flakestat analyze "${sources[@]}" --fail-on-flaky > /dev/null
fi
