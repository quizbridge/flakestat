"""Read JUnit XML test reports (pytest, Maven Surefire, Jest, Go, ... all write it)."""
import xml.etree.ElementTree as ET


def read_junit(path, commit, run, env=""):
    """Yield one history record per <testcase> in a JUnit XML file."""
    root = ET.parse(path).getroot()
    for case in root.iter("testcase"):
        name = case.get("name", "")
        classname = case.get("classname") or case.get("file") or ""
        test = f"{classname}::{name}" if classname else name
        if case.find("failure") is not None or case.find("error") is not None:
            outcome = "fail"
        elif case.find("skipped") is not None:
            outcome = "skip"
        else:
            outcome = "pass"
        yield {"test": test, "commit": commit, "run": str(run), "env": env, "outcome": outcome}
