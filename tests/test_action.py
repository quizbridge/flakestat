"""Run scripts/record.sh (the GitHub Action's body) against a local bare git repository."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
FIXTURE = Path(__file__).parent / "fixtures" / "run1.xml"

pytestmark = pytest.mark.skipif(shutil.which("git") is None or shutil.which("bash") is None,
                                reason="needs git and bash")


@pytest.fixture
def remote(tmp_path):
    path = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--quiet", "--bare", str(path)], check=True)
    return path


@pytest.fixture
def bin_dir(tmp_path):
    # a `flakestat` command that runs this checkout
    d = tmp_path / "bin"
    d.mkdir()
    exe = d / "flakestat"
    exe.write_text(f'#!/bin/sh\nPYTHONPATH="{ROOT / "src"}" exec "{sys.executable}" -m flakestat.cli "$@"\n')
    exe.chmod(0o755)
    return d


def record(tmp_path, remote, bin_dir, junit, run_id, attempt, sha="c0ffee", env="linux", fail="false"):
    runner = tmp_path / f"runner-{run_id}-{attempt}"
    runner.mkdir(parents=True)
    summary = runner / "summary.md"
    environ = {
        **os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "FS_JUNIT": str(junit), "FS_ENV": env, "FS_BRANCH": "flakestat-data", "FS_FAIL_ON_FLAKY": fail,
        "FS_TOKEN": "", "FS_REMOTE": str(remote), "GITHUB_REPOSITORY": "o/r", "GITHUB_SHA": sha,
        "GITHUB_RUN_ID": str(run_id), "GITHUB_RUN_ATTEMPT": str(attempt), "RUNNER_TEMP": str(runner),
        "GITHUB_STEP_SUMMARY": str(summary), "GITHUB_OUTPUT": str(runner / "output"),
    }
    proc = subprocess.run(["bash", str(ROOT / "scripts" / "record.sh")], env=environ,
                          capture_output=True, text=True)
    return proc, summary.read_text() if summary.exists() else ""


def branch_files(remote):
    out = subprocess.run(["git", "--git-dir", str(remote), "ls-tree", "-r", "--name-only", "flakestat-data"],
                         capture_output=True, text=True, check=True).stdout
    return sorted(out.split())


def test_rerun_of_same_commit_reveals_flaky_test(tmp_path, remote, bin_dir):
    proc, summary = record(tmp_path, remote, bin_dir, FIXTURE, 100, 1)
    assert proc.returncode == 0, proc.stderr
    assert branch_files(remote) == ["history/linux/100-1.jsonl"]  # branch created on first run
    assert "3 tests, 0 flaky" in summary

    # attempt 2 of the same run: the timeout test passes this time
    green = tmp_path / "green.xml"
    green.write_text(FIXTURE.read_text().replace('<failure message="TimeoutError">network timed out</failure>', ""))
    proc, summary = record(tmp_path, remote, bin_dir, green, 100, 2)
    assert proc.returncode == 0, proc.stderr
    assert branch_files(remote) == ["history/linux/100-1.jsonl", "history/linux/100-2.jsonl"]
    assert "`tests.test_api::test_timeout` | flaky (proven)" in summary

    proc, _ = record(tmp_path, remote, bin_dir, green, 101, 1, sha="beef", fail="true")
    assert proc.returncode == 1  # fail-on-flaky


def test_parallel_matrix_jobs_both_land(tmp_path, remote, bin_dir):
    from concurrent.futures import ThreadPoolExecutor
    # first job creates the branch, then four jobs push at the same time
    assert record(tmp_path, remote, bin_dir, FIXTURE, 5, 1, env="seed")[0].returncode == 0
    with ThreadPoolExecutor(4) as pool:
        procs = list(pool.map(lambda e: record(tmp_path / e, remote, bin_dir, FIXTURE, 6, 1, env=e)[0],
                              ["a", "b", "c", "d"]))
    assert [p.returncode for p in procs] == [0, 0, 0, 0], [p.stderr for p in procs]
    assert branch_files(remote) == [f"history/{e}/{r}.jsonl" for e, r in
                                    [("a", "6-1"), ("b", "6-1"), ("c", "6-1"), ("d", "6-1"), ("seed", "5-1")]]


def test_environment_label_is_sanitised_and_kept_apart(tmp_path, remote, bin_dir):
    proc, _ = record(tmp_path, remote, bin_dir, FIXTURE, 7, 1, env="windows / py3.12")
    assert proc.returncode == 0, proc.stderr
    assert branch_files(remote) == ["history/windows___py3.12/7-1.jsonl"]


def test_no_reports_is_a_warning_not_a_failure(tmp_path, remote, bin_dir):
    proc, summary = record(tmp_path, remote, bin_dir, tmp_path / "nothing-*.xml", 1, 1)
    assert proc.returncode == 0
    assert "no JUnit files match" in proc.stdout and summary == ""
