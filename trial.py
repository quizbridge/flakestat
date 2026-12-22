"""For the top 3 jobs: what do the log and the annotations of the newest failed attempt say?"""
import json, os, re, urllib.request, urllib.error
R = os.environ["REPO"]; T = os.environ["FLAPLOG_TOKEN"]; A = "https://api.github.com"
class NoAuth(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, h, new): return urllib.request.Request(new)
op = urllib.request.build_opener(NoAuth)
def get(p):
    return op.open(urllib.request.Request(A + p, headers={"Authorization": "Bearer " + T, "Accept": "application/vnd.github+json"}), timeout=60).read()
for j in json.load(open("out/scan.json"))["jobs"][:3]:
    print("=" * 30, json.dumps(j)); jid = j["example"].split("/job/")[-1]
    try:
        d = json.loads(get(f"/repos/{R}/actions/jobs/{jid}"))
        print("ATTEMPT", d["run_attempt"], d["conclusion"], d["head_sha"], d["started_at"], d["completed_at"])
        for x in json.loads(get(f"/repos/{R}/actions/runs/{d['run_id']}/jobs?filter=all&per_page=100"))["jobs"]:
            if x["name"] == d["name"]: print("  same job", x["run_attempt"], x["conclusion"], x["head_sha"][:9], x["html_url"], [s["name"] for s in x["steps"] if s["conclusion"] == "failure"])
        for a in json.loads(get(f"/repos/{R}/check-runs/{jid}/annotations")): print("  NOTE", a["annotation_level"], a["message"][:700])
    except Exception as e: print("ERR", e)
    try:
        log = get(f"/repos/{R}/actions/jobs/{jid}/logs").decode("utf-8", "replace").split("\n")
        log = [re.sub(r"^\S+Z ", "", l) for l in log]
        hits = [i for i, l in enumerate(log) if re.search(r"##\[error\]|FAILED|\bERROR\b|Error:|not ok|✘|timed out|Timeout|FAIL\b", l)]
        keep = sorted({k for i in hits[:12] + hits[-25:] for k in range(max(0, i - 2), min(len(log), i + 4))})
        for k in keep: print("  LOG", k, log[k][:260])
    except Exception as e: print("LOG ERR", e)
