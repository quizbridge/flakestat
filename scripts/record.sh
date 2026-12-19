#!/usr/bin/env bash
# Record this run's JUnit results on the data branch and write the report to the job summary.
# Inputs come from action.yml as FS_* environment variables.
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
auth=()
if [ -n "${FS_TOKEN:-}" ]; then
  auth=(-c "http.extraheader=AUTHORIZATION: basic $(printf 'x-access-token:%s' "$FS_TOKEN" | base64 | tr -d '\n')")
fi

# One new file per run and job, so parallel matrix jobs never edit the same file.
# If a push loses a race, start again from the branch as it is now.
for attempt in 1 2 3 4 5; do
  rm -rf "$work"
  if git "${auth[@]}" ls-remote --exit-code --heads "$remote" "$FS_BRANCH" >/dev/null 2>&1; then
    git "${auth[@]}" clone --quiet --depth 1 --branch "$FS_BRANCH" "$remote" "$work"
  else
    git init --quiet "$work"
    git -C "$work" checkout --quiet --orphan "$FS_BRANCH"
  fi
  out="$work/history/$safe_label/$run.jsonl"
  mkdir -p "$(dirname "$out")"
  rm -f "$out"
  flakestat ingest "${files[@]}" --history "$out" --commit "$GITHUB_SHA" --run "$run" --env "$FS_ENV"
  git -C "$work" add history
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

report="${RUNNER_TEMP}/flakestat-report.md"
flakestat analyze "$work/history" > "$report"
if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
  cat "$report" >> "$GITHUB_STEP_SUMMARY"
fi
echo "report=$report" >> "${GITHUB_OUTPUT:-/dev/null}"

if [ "$FS_FAIL_ON_FLAKY" = "true" ]; then
  flakestat analyze "$work/history" --fail-on-flaky > /dev/null
fi
