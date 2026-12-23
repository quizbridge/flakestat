"""Build history from past GitHub Actions runs that uploaded JUnit XML as artifacts."""
import hashlib
import http.client
import io
import json
import re
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

from flaplog.junit import read_junit


def safe(label):
    """A folder name for a label. Letters outside ASCII become numbers, so that 测试 and 构建 do not share a folder."""
    label = "".join(c if c.isascii() else c.encode("utf-8", "surrogateescape").hex() for c in label)
    name = re.sub(r"[^A-Za-z0-9._-]", "_", label).lstrip(".") or "default"  # not "..", not ".git"
    return name if len(name) <= 100 else f"{name[:80]}-{hashlib.sha256(name.encode()).hexdigest()[:12]}"


def _open(url, token):
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                               "X-GitHub-Api-Version": "2022-11-28"})
    if token:
        # unredirected: artifact downloads redirect to blob storage, which must not get the token
        req.add_unredirected_header("Authorization", f"Bearer {token}")
    return urllib.request.urlopen(req, timeout=60)


def _json(url, token, wait=2, tries=4):
    for attempt in range(tries):
        try:
            with _open(url, token) as resp:
                return json.loads(resp.read())
        except (http.client.HTTPException, ConnectionError, TimeoutError):  # long answers can also end halfway
            if attempt == tries - 1:
                raise urllib.error.HTTPError(url, 504, "the connection broke off", {}, None) from None
            time.sleep(wait * 2 ** attempt)
        except urllib.error.HTTPError as e:
            if e.code < 500 or attempt == tries - 1:  # long listings now and then end in "502 Bad Gateway"
                raise
            time.sleep(wait * 2 ** attempt)


def runs(api, repo, token, workflow=None, branch=None, max_runs=100):
    """Completed runs, newest first. Pull request runs are left out: unmerged code should not shape the history."""
    if branch is None:
        branch = _json(f"{api}/repos/{repo}", token)["default_branch"]
    base = f"{api}/repos/{repo}/actions/" + (f"workflows/{workflow}/runs" if workflow else "runs")
    query = "status=completed&per_page=100" + (f"&branch={urllib.request.quote(branch, safe='')}" if branch != "*" else "")
    page, found = 1, []
    while len(found) < max_runs:
        batch = _json(f"{base}?{query}&page={page}", token).get("workflow_runs", [])
        found += [r for r in batch if not str(r.get("event", "")).startswith("pull_request")]
        if len(batch) < 100:
            break
        page += 1
    return found[:max_runs]


def _artifacts(api, repo, token, run_id):
    """All artifacts of a run as (attempt, artifact), oldest first.

    When a job is run again, its artifact is listed a second time under the same name; that pair --
    red, then green, on one commit -- is the best evidence there is, so number them 1, 2, ...
    """
    page, found = 1, []
    while True:
        batch = _json(f"{api}/repos/{repo}/actions/runs/{run_id}/artifacts?per_page=100&page={page}", token).get("artifacts", [])
        found += batch
        if len(batch) < 100:
            break
        page += 1
    seen = Counter()
    for art in sorted(found, key=lambda a: a.get("id", 0)):
        seen[art["name"]] += 1
        yield seen[art["name"]], art


def backfill(api, repo, token, out, artifact_pattern=r"junit|test", env=None,
             workflow=None, branch=None, max_runs=100):
    """Write out/<env>/<run>-<attempt>.jsonl for every matching artifact; skip files that exist.

    Returns (files written, runs looked at, problems) where problems lists artifacts
    that could not be downloaded or read; the rest is still written.
    """
    pattern = re.compile(artifact_pattern, re.I)
    written, problems = 0, []
    found = runs(api, repo, token, workflow, branch, max_runs)
    for run in reversed(found):  # oldest first
        files = defaultdict(list)  # with one env for all, several artifacts share a file
        for attempt, art in _artifacts(api, repo, token, run["id"]):
            run_id = f"{run['id']}-{attempt}"
            if art.get("expired") or not pattern.search(art["name"]):
                continue
            label = env if env is not None else art["name"]
            target = Path(out) / safe(label) / f"{run_id}.jsonl"
            if target.exists():
                continue
            try:
                with _open(art["archive_download_url"], token) as resp:
                    archive = zipfile.ZipFile(io.BytesIO(resp.read()))
                records = []
                for name in sorted(archive.namelist()):
                    if name.lower().endswith(".xml"):
                        try:
                            with archive.open(name) as f:
                                records += read_junit(f, run["head_sha"], run_id, label)
                        except (ET.ParseError, ValueError, LookupError) as e:
                            problems.append(f"run {run['id']} artifact {art['name']}, {name}: {e}")
            except (urllib.error.URLError, OSError, zipfile.BadZipFile) as e:
                problems.append(f"run {run['id']} artifact {art['name']}: {getattr(e, 'reason', e)}")
                continue
            if records:
                files[target] += records
        for target, records in files.items():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
            written += 1
    return written, len(found), problems
