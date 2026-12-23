"""Input as it really arrives: colours in reports, letters Windows cannot print, wrong and missing files."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from flaplog.backfill import safe
from flaplog.cli import main

FIXTURE = Path(__file__).parent / "fixtures" / "run1.xml"


def rec(test, outcome, run="1", commit="c1"):
    return json.dumps({"test": test, "commit": commit, "run": run, "env": "", "outcome": outcome}) + "\n"


def ingest(tmp_path, *reports):
    main(["ingest", *map(str, reports), "--history", str(tmp_path / "h.jsonl"), "--commit", "c1", "--run", "1"])
    return {r["test"]: r["outcome"] for r in map(json.loads, (tmp_path / "h.jsonl").read_text("utf-8").splitlines())}


@pytest.mark.parametrize("colour", [b"\x1b[31m", b"&#x1B;[31m", b"&#27;[31m", b"\x00"])
def test_terminal_colours_do_not_lose_the_failures(tmp_path, colour):
    # written by the JUnit reporter of Node.js, for one; XML does not allow these characters
    report = tmp_path / "r.xml"
    report.write_bytes(b'<testsuite><testcase name="a"><failure message="' + colour + b'red"/></testcase>'
                       b'<testcase name="caf\xc3\xa9 &#65;"/></testsuite>')
    assert ingest(tmp_path, report) == {"a": "fail", "café A": "pass"}


@pytest.mark.parametrize("encoding", ["gb2312", "bogus"])
def test_a_report_in_an_unknown_encoding_does_not_stop_the_others(tmp_path, capsys, encoding):
    odd = tmp_path / "odd.xml"
    odd.write_text(f'<?xml version="1.0" encoding="{encoding}"?><testsuite><testcase name="a"/></testsuite>')
    assert len(ingest(tmp_path, odd, FIXTURE)) == 4
    assert "warning" in capsys.readouterr().err


@pytest.mark.parametrize("encoding", ["cp1252", "ascii"])
def test_redirected_output_is_utf8(tmp_path, encoding):
    # as on Windows, where the action writes the job summary this way
    history = tmp_path / "h.jsonl"
    history.write_text(rec("t[✓ 你好]", "pass") + rec("t[✓ 你好]", "fail", run="2"), "utf-8")
    for command in (["analyze", str(history)], ["pr-comment", "--history", str(history), "--current", str(history)]):
        done = subprocess.run([sys.executable, "-m", "flaplog.cli", *command], capture_output=True,
                              env={**os.environ, "PYTHONIOENCODING": encoding, "PYTHONUTF8": "0"})
        assert done.returncode == 0, done.stderr.decode()
        assert "t[✓ 你好]" in done.stdout.decode("utf-8") and "–" in done.stdout.decode("utf-8")


@pytest.mark.parametrize("content", ["<testsuite/>", "[1]\n", '{"test": "t"}\n', '{"test": "t", "commit": "c", "outcome": "?"}\n'])
@pytest.mark.parametrize("command", [["analyze", "H"], ["compare", "--history", "H", "--current", "H"],
                                     ["pr-comment", "--history", "H", "--current", "H"]])
def test_a_file_that_is_no_history_gives_a_message(tmp_path, capsys, command, content):
    history = tmp_path / "h.jsonl"
    history.write_text(content)
    assert main([str(history) if a == "H" else a for a in command]) == 1
    assert "h.jsonl, line 1: " in capsys.readouterr().err


@pytest.mark.parametrize("command", [["prune", "no", "--keep-runs", "3"], ["pr-comment", "--history", "no", "--current", "no"],
                                     ["ingest", str(FIXTURE), "--history", "no/h.jsonl", "--commit", "c", "--run", "1"],
                                     ["analyze", "no"], ["compare", "--history", "no", "--current", "no"]])
def test_missing_files_give_a_message(tmp_path, capsys, monkeypatch, command):
    monkeypatch.chdir(tmp_path)
    assert main(command) == 1
    assert capsys.readouterr().err.startswith(f"flaplog {command[0]}: ")


def test_results_without_a_run_cannot_be_compared(tmp_path, capsys):
    history = tmp_path / "h.jsonl"
    history.write_text('{"test": "t", "commit": "c", "outcome": "pass"}\n')  # enough for `analyze`
    assert main(["analyze", str(history)]) == 0
    assert main(["compare", "--history", str(history), "--current", str(history)]) == 1
    assert "a result has no 'run'" in capsys.readouterr().err


def test_a_comment_fits_into_githubs_limit(tmp_path, capsys):
    names = [f"test_{i:03d}_" + "x" * 300 for i in range(250)]
    (tmp_path / "h.jsonl").write_text("".join(rec(n, "pass") for n in names))
    (tmp_path / "c.jsonl").write_text("".join(rec(n, "fail", run="2", commit="c2") for n in names))
    main(["pr-comment", "--history", str(tmp_path / "h.jsonl"), "--current", str(tmp_path / "c.jsonl"), "--compare"])
    assert len(capsys.readouterr().out) < 65536


def test_overlapping_patterns_read_a_file_once(tmp_path, capsys):
    (tmp_path / "x.xml").write_text('<testsuite><testcase name="t"/></testsuite>')
    main(["ingest", str(tmp_path / "x.xml"), str(tmp_path / "*.xml"), "--history", str(tmp_path / "h"), "--commit", "c", "--run", "1", "--env=-py3"])
    assert "+1 results from 1 file(s)" in capsys.readouterr().out


def test_numbers_as_commits_and_results_without_a_run(tmp_path, capsys):
    (tmp_path / "h").write_text("".join(f'{{"test": "t", "commit": 5, "outcome": "{o}"}}\n' for o in ("pass", "fail", "fail")))
    assert main(["analyze", str(tmp_path / "h")]) == 0
    assert "in **2 of 3** recorded runs" in capsys.readouterr().out


def test_a_pattern_that_is_no_pattern(tmp_path, capsys, monkeypatch):
    assert main(["backfill", "--repo", "o/r", "--out", str(tmp_path), "--artifact", "("]) == 1
    assert "flaplog backfill:" in capsys.readouterr().err


def test_folder_names_for_labels():
    assert [safe(x) for x in ("..", ".git", "a/b", "")] == ["default", "git", "a_b", "default"]
    assert len(safe("测试" * 60)) < 100 and safe("x" * 300) != safe("x" * 299 + "y")
