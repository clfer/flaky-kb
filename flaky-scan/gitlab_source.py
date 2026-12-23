"""GitLab as a source of `flaky_scan.py` (scan.json "gitlab"): network calls only.

Everything is read without a token: pipelines, merge requests and jobs over GraphQL, and the JUnit file of a failed job
over its artifact address. The calls share one pace: they start `delay` seconds apart at least, whatever the number of threads.
A refusal (401, 403) stops the scan: it is the site's answer, not an error to work around.
Standard library only.
"""
from __future__ import annotations

import gzip
import http.client
import io
import json
import re
import sys
import threading
import time
import urllib.error
import urllib.request

USER_AGENT = "flaky-scan/1.0 (read-only CI test-report reader)"
MAX_REPORT = 100_000_000  # bytes of one JUnit file, uncompressed
FINISHED = {"FAILED": "failure", "SUCCESS": "success"}


class Retryable(RuntimeError):
    """A call that failed for a reason that passes (429, 5xx, network) and still failed after the retries."""


class Refused(SystemExit):
    """401 or 403: the scan stops. A SystemExit, so that no `except RuntimeError` goes on with the next call."""


JOBS = ("jobs(first: 100, statuses: [FAILED]) { pageInfo { hasNextPage endCursor } nodes { id name retried allowFailure "
        "artifacts { nodes { fileType downloadPath } } } }")
PIPELINE = "id status source ref sha createdAt updatedAt project { fullPath } " + JOBS
PAGE = "pageInfo { hasNextPage endCursor }"
MR = "mergeRequest { iid targetBranch }"

PIPELINES = """query($project: ID!, $source: String!, $status: PipelineStatusEnum!, $since: Time!, $after: String) {
  project(fullPath: $project) { pipelines(first: 100, after: $after, source: $source, status: $status, updatedAfter: $since) {
    %s nodes { %s sourceJob { name } %s upstream { id source ref %s } } } } }""" % (PAGE, PIPELINE, MR, MR)

MERGE_REQUESTS = """query($project: ID!, $since: Time!, $after: String) {
  project(fullPath: $project) { mergeRequests(first: 40, after: $after, updatedAfter: $since, sort: UPDATED_ASC) {
    %s nodes { iid targetBranch pipelines(first: 20, updatedAfter: $since) { %s nodes { %s
      downstream(first: 20) { %s nodes { %s sourceJob { name } } } } } } } } }""" % (PAGE, PAGE, PIPELINE, PAGE, PIPELINE)

MR_PIPELINES = """query($project: ID!, $iid: String!, $since: Time!, $after: String) {
  project(fullPath: $project) { mergeRequest(iid: $iid) { pipelines(first: 20, after: $after, updatedAfter: $since) {
    %s nodes { %s downstream(first: 20) { %s nodes { %s sourceJob { name } } } } } } } }""" % (PAGE, PIPELINE, PAGE, PIPELINE)

PIPELINE_JOBS = """query($project: ID!, $id: CiPipelineID!, $status: CiJobStatus!, $after: String) {
  project(fullPath: $project) { pipeline(id: $id) { jobs(first: 100, after: $after, statuses: [$status]) {
    %s nodes { id name retried allowFailure artifacts { nodes { fileType downloadPath } } } } } } }""" % PAGE

DOWNSTREAM = """query($project: ID!, $id: CiPipelineID!, $after: String) {
  project(fullPath: $project) { pipeline(id: $id) { downstream(first: 50, after: $after) {
    %s nodes { %s sourceJob { name } } } } } }""" % (PAGE, PIPELINE)


def number(gid):
    """123 of `gid://gitlab/Ci::Build/123`."""
    return int(str(gid).rsplit("/", 1)[-1])


class Client:
    """One GitLab host. `opener`, `clock` and `sleep` are replaced by the selftest."""

    def __init__(self, host, delay=0.5, opener=None, clock=time.monotonic, sleep=time.sleep):
        self.host, self.delay = host, delay
        self.opener = opener or (lambda req: urllib.request.urlopen(req, timeout=90))
        self.clock, self.sleep = clock, sleep
        self.lock, self.next_at, self.calls, self.refused = threading.Lock(), 0.0, 0, ""

    def turn(self):
        """Wait for this call's turn: calls start `delay` seconds apart at least, whatever the number of threads. None
        starts after a refusal."""
        while True:
            if self.refused:
                raise Refused(self.refused)
            with self.lock:
                pause = self.next_at - self.clock()
                if pause <= 0:
                    self.next_at = self.clock() + self.delay
                    self.calls += 1
                    return
            self.sleep(pause)

    def fetch(self, path, data=None, tries=5):
        """Bytes of `https://<host><path>`, by POST when `data` is given. Retryable, or RuntimeError when permanent."""
        url = path if path.startswith("https://") else f"https://{self.host}{path}"
        err = ""
        for attempt in range(tries):
            headers = {"User-Agent": USER_AGENT, **({"Content-Type": "application/json"} if data else {})}
            wait = 10 * (attempt + 1)
            self.turn()
            try:
                with self.opener(urllib.request.Request(url, data=data, headers=headers)) as r:
                    return r.read()
            except urllib.error.HTTPError as e:
                if e.code in (401, 403):
                    self.refused = (f"{url}: HTTP {e.code}: the site refuses this read, the scan stops here. What is "
                                    "already stored is kept; do not run it again before knowing why.")
                    raise Refused(self.refused)
                if e.code != 429 and e.code < 500:
                    raise RuntimeError(f"{url}: HTTP {e.code}")
                err = f"HTTP {e.code}"
                after = (e.headers or {}).get("Retry-After") or ""
                wait = max(wait, min(int(after), 3600)) if after.isdigit() else wait
            except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
                err = f"network error {type(e).__name__}"
            if attempt + 1 < tries:
                print(f"{self.host}: {err}, trying again in {wait} s", file=sys.stderr, flush=True)
                with self.lock:  # the other threads wait too: the site is slow or asks for a pause
                    self.next_at = max(self.next_at, self.clock() + wait)
        raise Retryable(f"{url} failed after retries: {err}")

    def graphql(self, query, **variables):
        body = self.fetch("/api/graphql", json.dumps({"query": query, "variables": variables}).encode())
        try:
            d = json.loads(body)
        except ValueError:
            raise Retryable("GraphQL: the answer is not JSON")
        if d.get("errors"):  # a partial answer would look like a complete listing
            text = "; ".join(str(e.get("message")) for e in d["errors"])[:300]
            raise (Retryable if re.search(r"timeout|timed out|internal server", text, re.I) else RuntimeError)(f"GraphQL: {text}")
        return d["data"]

    def pages(self, query, path, **variables):
        """The nodes of every page of the connection at `path` (keys from the root of the answer)."""
        after = None
        while True:
            node = self.graphql(query, after=after, **variables)
            for key in path:
                node = (node or {}).get(key)
            if node is None:
                raise RuntimeError(f"GraphQL: nothing at {'.'.join(path)} for {variables}")
            yield from node["nodes"]
            if not node["pageInfo"]["hasNextPage"]:
                return
            if node["pageInfo"]["endCursor"] in (None, after):
                raise RuntimeError(f"GraphQL: {'.'.join(path)} says there is a next page and gives no cursor")
            after = node["pageInfo"]["endCursor"]

    def jobs(self, project, pipeline, status):
        return list(self.pages(PIPELINE_JOBS, ("project", "pipeline", "jobs"), project=project,
                               id=f"gid://gitlab/Ci::Pipeline/{pipeline}", status=status))

    def report(self, path):
        """Text of a JUnit artifact (`downloadPath` of a job): GitLab stores it gzipped."""
        data = self.fetch(path)
        if data[:2] == b"\x1f\x8b":
            try:
                with gzip.GzipFile(fileobj=io.BytesIO(data)) as f:
                    data = f.read(MAX_REPORT + 1)
            except (OSError, EOFError) as e:
                raise RuntimeError(f"{path}: damaged gzip file ({type(e).__name__})")
        if len(data) > MAX_REPORT:
            raise RuntimeError(f"{path}: larger than {MAX_REPORT} bytes")
        return data.decode("utf-8", errors="replace")


def run_of(client, repo, node, mr=None, parent=None):
    """One pipeline as a run of flaky_scan.py. `mr`: its merge request {iid, targetBranch}; `parent`: the parent's
    {id, source, ref}, for a child pipeline."""
    pid, project = number(node["id"]), node["project"]["fullPath"]
    jobs = node["jobs"]["nodes"]
    if node["jobs"]["pageInfo"]["hasNextPage"]:
        jobs = client.jobs(project, pid, "FAILED")
    return {
        "id": pid, "status": node["status"], "conclusion": FINISHED.get(node["status"], ""),
        "workflow": ((node.get("sourceJob") or {}).get("name") or "child") if parent else "main",
        "event": (parent or node)["source"] or "",
        "branch": f"!{mr['iid']}" if mr else node["ref"] or "", **({"base": mr["targetBranch"]} if mr else {}),
        "sha": (node["sha"] or "")[:10], "created_at": node["createdAt"], "updated_at": node["updatedAt"],
        **({"project": project} if project != repo else {}), **({"parent": number(parent["id"])} if parent else {}),
        "failed_jobs": [{"id": number(j["id"]), "name": j["name"], "retried": bool(j["retried"]),
                         "allow_failure": bool(j["allowFailure"]),
                         "report": next((a["downloadPath"] for a in (j.get("artifacts") or {}).get("nodes") or []
                                         if a["fileType"] == "JUNIT" and a["downloadPath"]), None)} for j in jobs]}


def list_runs(client, repo, events, since, forks=True, step=lambda label, items: items):
    """{pipeline id: run} of the finished pipelines updated since `since` (YYYY-MM-DD) whose source, or whose parent's
    source for a child, is in `events`: the ones of `repo`, and with `forks` those of its merge requests wherever they
    ran. Both listings are read whole. `step(label, items)` shows progress."""
    since, runs = f"{since}T00:00:00Z", {}

    def add(run):
        if run["conclusion"] and run["event"] in events:
            runs.setdefault(run["id"], run)
    for source in list(events) + ["parent_pipeline"]:
        for status in FINISHED:
            for n in step(f"list {status.lower()} pipelines, {source}", client.pages(
                    PIPELINES, ("project", "pipelines"), project=repo, source=source, status=status, since=since)):
                up = n.get("upstream")
                if source == "parent_pipeline" and not up:
                    continue  # the parent is gone or hidden: neither its source nor its branch is known
                add(run_of(client, repo, n, n.get("mergeRequest") or (up or {}).get("mergeRequest"), up))
    if not forks or "merge_request_event" not in events:
        return runs
    for mr in step("list merge requests", client.pages(MERGE_REQUESTS, ("project", "mergeRequests"), project=repo, since=since)):
        found = mr["pipelines"]["nodes"]
        if mr["pipelines"]["pageInfo"]["hasNextPage"]:
            found = client.pages(MR_PIPELINES, ("project", "mergeRequest", "pipelines"), project=repo, iid=mr["iid"], since=since)
        for n in found:
            # a merge request also lists the branch pipelines of its head: another source, left to their own listing
            if n["source"] != "merge_request_event":
                continue
            if number(n["id"]) not in runs:
                add(run_of(client, repo, n, mr))
            children = n["downstream"]["nodes"]
            if n["downstream"]["pageInfo"]["hasNextPage"]:
                children = client.pages(DOWNSTREAM, ("project", "pipeline", "downstream"),
                                        project=n["project"]["fullPath"], id=n["id"])
            for c in children:
                if number(c["id"]) not in runs:
                    add(run_of(client, repo, c, mr, n))
    return runs
