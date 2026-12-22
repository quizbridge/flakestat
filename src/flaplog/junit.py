"""Read JUnit XML test reports (pytest, Maven Surefire, Jest, Go, ... all write it)."""
import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

# Colours and other terminal codes, as they are or as &#27;. XML allows neither, but Node.js, for one, writes them.
CONTROL = re.compile(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]|&#(?:x0*(?:[0-8bcef]|1[0-9a-f])|0*(?:[0-8]|1[1245-9]|2\d|3[01]));", re.I)
REPEAT = re.compile(r"(?:(?<=\[)|-)(\d+)-(\d+)\]$")  # pytest-repeat: test_x[2-10], test_x[param-2-10]


def _repeats(names):
    """name -> (name without the counter, number) for tests that pytest-repeat ran several times.

    test_add[2-3] can also be an ordinary parametrised test, so all numbers 1..N have to be there.
    """
    found = defaultdict(dict)
    for name in names:
        m = REPEAT.search(name)
        if m:
            base = (name[:m.start()] + "]").removesuffix("[]")
            found[base, int(m[2])][int(m[1])] = name
    return {name: (base, i) for (base, n), numbered in found.items()
            if n > 1 and sorted(numbered) == list(range(1, n + 1)) for i, name in numbered.items()}


def _parse(source):
    data = source.read() if hasattr(source, "read") else Path(source).read_bytes()
    try:
        return ET.fromstring(data)
    except ET.ParseError:
        return ET.fromstring(CONTROL.sub(b"", data))


def read_junit(path, commit, run, env=""):
    """Yield one history record per <testcase> in a JUnit XML file.

    Maven Surefire (rerunFailingTestsCount) and Gradle's test-retry plugin (mergeReruns) mark a test
    that failed and then passed in the same run with <flakyFailure> / <flakyError>, one per failed try.
    Each try becomes a record of its own, numbered by "attempt".

    The repetitions of a test under pytest-repeat are records of one test, numbered by "sample".
    """
    cases = []
    for case in _parse(path).iter("testcase"):
        name = case.get("name", "")
        classname = case.get("classname") or case.get("file") or ""
        cases.append((f"{classname}::{name}" if classname else name, case))
    repeats = _repeats(test for test, _ in cases)
    for test, case in cases:
        if case.find("failure") is not None or case.find("error") is not None:
            outcome = "fail"
        elif case.find("skipped") is not None:
            outcome = "skip"
        else:
            outcome = "pass"
        rec = {"test": test, "commit": commit, "run": str(run), "env": env, "outcome": outcome}
        if test in repeats:
            rec["test"], rec["sample"] = repeats[test]
        retries = len(case.findall("flakyFailure")) + len(case.findall("flakyError"))
        if retries and outcome == "pass":
            for n in range(1, retries + 1):
                yield {**rec, "outcome": "fail", "attempt": n}
            rec["attempt"] = retries + 1
        yield rec
