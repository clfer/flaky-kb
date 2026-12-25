#!/usr/bin/env python3
"""Read-only PR status for status-board records (used by the flaky-kb-board-refresh skill).

usage: pr_status.py [--ignore-bots LOGIN,...] [--quiet] < records.json
stdin: JSON array of records, each {"id", "repo", "host"?, "pr_url"?, "fork_repo"?, "fix_branch"?, "since"?}
(`since` = the record's `pr_checked_at`, written by the refresh skill only; only activity after it is returned,
all of it when `since` is empty).
stderr: a progress line every 10 s, none with --quiet.
stdout: one compact JSON line per record:
  {"id", "pr", "state": open|closed|merged|none|unknown, "pushed"?, "draft", "head",
   "checks": {"success": n, "failure": n, "pending": n} | "unknown" | "none" | "n/a",
   "new": [{"at", "user", "kind", "author"?, "state"?, "event"?, "text"?}] | "unknown",
   "updated": time of the PR's last activity, "source": api|search, "error"?}
`new` lists, oldest first, the reviews, comments, line comments and timeline
events (draft/ready, closed/reopened/merged, review requests, labels, pushes)
after `since`; `author: true` marks the PR author's own; bots are dropped: logins ending in `[bot]` and
those given to `--ignore-bots` (bot accounts without the suffix, a setting of the analysis).
It is "unknown", with `error` and `activity_since`, when one of those reads failed: never an empty list.
`pushed` (only with state `none` and a `fix_branch`): true or false, whether the branch exists on `fork_repo`;
"unknown", with `error`, when the read failed.
`new_pr_url`: the PR opened from `fix_branch` of `fork_repo`, for a record without `pr_url`; never one from another fork.
State `unknown`, with `error`: the PR could not be read, the search for a record's PR failed, or the record gives a
`fix_branch` and no `fork_repo`; never `none`.

Full API works only for repositories attached to the session. Otherwise it
falls back to the search API plus `git ls-remote` (head SHA): checks and
`new` are "unknown", and `activity_since` tells whether the PR changed after
`since`, true when `since` is empty (then attach the repo to read what happened).

A record with `host` (a GitLab host), or whose `pr_url` is a merge request's address, is read from that GitLab over
GraphQL without a token, `source` "gitlab": `checks` counts the head pipeline as one check, `pushed` comes from
`git ls-remote`. Comments need a token there: `new` is always "unknown", with `activity_since` and `comments`.
Standard library only; needs `gh` and `git`.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time

FAILED = {"failure", "timed_out", "cancelled", "action_required", "startup_failure", "stale"}


def gh(path, *args):
    """Return (data, None) or (None, error message). With --paginate, data is the items of every page."""
    p = subprocess.run(["gh", "api", "-X", "GET", path, *args], capture_output=True, text=True)
    if p.returncode:
        msg = (p.stderr or p.stdout).strip().splitlines()
        return None, msg[0][:160] if msg else "gh failed"
    if "--paginate" not in args:
        return json.loads(p.stdout or "null"), None
    # Depending on its version, gh prints one merged array or one array per page. --slurp needs gh >= 2.48.
    items, text, dec = [], p.stdout.strip(), json.JSONDecoder()
    while text:
        page, end = dec.raw_decode(text)
        items += page
        text = text[end:].lstrip()
    return items, None


BOTS = set()  # bot accounts without the [bot] suffix, from --ignore-bots
EVENTS = {"convert_to_draft", "ready_for_review", "closed", "reopened", "merged",
          "review_requested", "review_request_removed", "labeled", "unlabeled",
          "head_ref_force_pushed", "base_ref_changed", "renamed"}


def activity(pr_author, items, kind, since):
    out = []
    for it in items or []:
        user = (it.get("user") or it.get("actor") or {}).get("login", "")
        at = it.get("submitted_at") or it.get("created_at") or ""
        if not user or user.endswith("[bot]") or user in BOTS or (since and at <= since):
            continue
        row = {"at": at, "user": user, "kind": kind}
        if user == pr_author:
            row["author"] = True
        if kind == "event":
            if it.get("event") not in EVENTS:
                continue
            row["event"] = it["event"]
            if it.get("label"):
                row["text"] = it["label"].get("name")
        if it.get("state"):
            row["state"] = it["state"]
        if it.get("body"):
            row["text"] = " ".join(it["body"].split())[:300]
        out.append(row)
    return out


def checks(repo, sha):
    runs, total, page = [], None, 1
    while total is None or len(runs) < total:
        data, err = gh(f"repos/{repo}/commits/{sha}/check-runs", "-f", "per_page=100", "-f", f"page={page}")
        if err:
            return "unknown"
        found, total = data.get("check_runs", []), data.get("total_count", 0)
        if not found and len(runs) < total:  # a missing run may be a failed one
            return "unknown"
        runs += found
        page += 1
    c = {"success": 0, "failure": 0, "pending": 0}
    for r in runs:
        if r.get("status") != "completed":
            c["pending"] += 1
        elif r.get("conclusion") in FAILED:
            c["failure"] += 1
        else:
            c["success"] += 1
    st, err = gh(f"repos/{repo}/commits/{sha}/status")
    if not err and st.get("total_count"):  # ignore an empty combined status
        for s in st.get("statuses", []):
            key = {"success": "success", "pending": "pending"}.get(s.get("state"), "failure")
            c[key] += 1
    return c if sum(c.values()) else "none"


def full(repo, num, since):
    pr, err = gh(f"repos/{repo}/pulls/{num}")
    if err:
        return None, err
    state = "merged" if pr.get("merged") else pr["state"]
    author = pr["user"]["login"]
    new, failed = [], None
    for kind, path in {"review": f"pulls/{num}/reviews", "comment": f"issues/{num}/comments",
                       "line-comment": f"pulls/{num}/comments", "event": f"issues/{num}/timeline"}.items():
        items, err = gh(f"repos/{repo}/{path}", "-f", "per_page=100", "--paginate")
        if err:
            failed = f"{path}: {err}"
            break
        new += activity(author, items, kind, since)
    out = {
        "state": state, "draft": pr.get("draft", False), "head": pr["head"]["sha"][:10],
        "checks": checks(repo, pr["head"]["sha"]) if state == "open" else "n/a",
        "new": sorted(new, key=lambda row: row["at"]),
        "updated": pr.get("updated_at"), "source": "api",
    }
    if failed:
        out.update(new="unknown", error=failed, activity_since=not since or (pr.get("updated_at") or "") > since)
    return out, None


def fallback(repo, num, since):
    res, err = gh("search/issues", "-f", f"q=repo:{repo} is:pr {num}")
    item = next((i for i in (res or {}).get("items", []) if i.get("number") == num), None)
    if not item:
        return {"state": "unknown", "source": "search", "error": err or "PR not found by search"}
    merged = (item.get("pull_request") or {}).get("merged_at")
    p = subprocess.run(["git", "ls-remote", f"https://github.com/{repo}", f"refs/pull/{num}/head"],
                       capture_output=True, text=True)
    return {
        "state": "merged" if merged else item["state"], "draft": item.get("draft", False),
        "head": p.stdout.split()[0][:10] if p.stdout else None,
        "checks": "unknown", "new": "unknown", "comments": item.get("comments", 0),
        "activity_since": not since or (item.get("updated_at") or "") > since,
        "updated": item.get("updated_at"), "source": "search",
    }


def heads(repo, *refs):
    """{ref: sha} of a public GitHub repository, without the API; None when git cannot read it."""
    p = subprocess.run(["git", "ls-remote", f"https://github.com/{repo}", *refs], capture_output=True, text=True,
                       env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    return None if p.returncode else {ref: sha for sha, ref in (ln.split("\t") for ln in p.stdout.splitlines())}


def find_pr(repo, branch, fork):
    """The newest PR opened from `branch` of `fork`: (its url or "", None) or (None, error message). Never another's: the
    search's `head:` matches the start of a branch name, in every fork, so a PR it finds counts only when its head is
    the commit of our branch."""
    if not fork:
        return None, "no fork_repo given"
    owner = fork.split("/")[0].lower()
    found, err = gh(f"repos/{repo}/pulls", "-f", "state=all", "-f", f"head={owner}:{branch}", "-f", "per_page=100")
    if not err:  # exact on the owner and the branch; an owner may hold the branch in another fork
        ours = [x for x in found if x["head"]["ref"] == branch
                and ((x["head"].get("repo") or {}).get("full_name") or fork).lower() == fork.lower()]
        return max(ours, key=lambda x: x["number"])["html_url"] if ours else "", None
    res, err = gh("search/issues", "-f", f"q=repo:{repo} is:pr head:{branch}", "-f", "per_page=100")
    if err:
        return None, err
    items = {f"refs/pull/{x['number']}/head": x for x in res.get("items", [])}
    if not items:
        return "", None
    ref = f"refs/heads/{branch}"
    mine, theirs = heads(fork, "refs/heads/*"), heads(repo, *items)
    if mine is None or theirs is None:
        return None, "git ls-remote failed: the PRs the search found cannot be told from ours"
    ours = [x for r, x in items.items() if mine.get(ref) and theirs.get(r) == mine[ref]]
    if ours:
        return max(ours, key=lambda x: x["number"])["html_url"], None
    others = {sha for r, sha in mine.items() if r != ref}  # a PR of another branch of ours: another record's
    unsure = [x["number"] for r, x in items.items() if (x.get("user") or {}).get("login", "").lower() == owner
              and theirs.get(r) not in others]
    return (None, f"#{unsure[0]} may be ours: its head is not our branch's commit") if unsure else ("", None)


MR_URL = re.compile(r"^https://([\w.-]+)/([\w./-]+?)/-/merge_requests/(\d+)")
MR_FIELDS = "iid webUrl state draft diffHeadSha updatedAt userNotesCount headPipeline { status } sourceProject { fullPath }"
PIPELINE = {"SUCCESS": "success", "FAILED": "failure", "CANCELED": "failure"}
GITLAB = {}  # host -> client


def gitlab(host):
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "flaky-scan"))
    import gitlab_source
    return GITLAB.setdefault(host, gitlab_source.Client(host, 1))


def merge_request(host, project, since, iid=None, branch=None, fork=""):
    """The status of one merge request, by number or as the newest from `branch` of `fork`; None when there is none."""
    pick = "mergeRequest(iid: $iid)" if iid else "mergeRequests(sourceBranches: [$branch], first: 100, sort: CREATED_DESC)"
    var = "$iid: String!" if iid else "$branch: String!"
    fields = MR_FIELDS if iid else f"nodes {{ {MR_FIELDS} }}"
    try:
        got = gitlab(host).graphql(f"query($project: ID!, {var}) {{ project(fullPath: $project) {{ {pick} {{ {fields} }} }} }}",
                                   project=project, **({"iid": str(iid)} if iid else {"branch": branch}))["project"]
    except (RuntimeError, SystemExit) as e:  # SystemExit: refused
        return {"state": "unknown", "source": "gitlab", "error": str(e)[:160]}
    if not got:
        return {"state": "unknown", "source": "gitlab", "error": "project not found"}
    mr = got["mergeRequest"] if iid else next(  # another project may have a branch of the same name
        (x for x in got["mergeRequests"]["nodes"] if ((x["sourceProject"] or {}).get("fullPath") or "").lower() == fork.lower()), None)
    if not mr:
        return {"state": "unknown", "source": "gitlab", "error": "merge request not found"} if iid else None
    state = {"opened": "open", "locked": "open"}.get(mr["state"], mr["state"])
    c = {"success": 0, "failure": 0, "pending": 0}
    status = (mr["headPipeline"] or {}).get("status")
    if status and status != "SKIPPED":
        c[PIPELINE.get(status, "pending")] = 1
    return {"pr_url": mr["webUrl"], "pr": f"{project}!{mr['iid']}", "state": state, "draft": mr["draft"],
            "head": (mr["diffHeadSha"] or "")[:10] or None,
            "checks": "n/a" if state != "open" else c if sum(c.values()) else "none",
            "new": "unknown", "comments": mr["userNotesCount"], "activity_since": not since or mr["updatedAt"] > since,
            "updated": mr["updatedAt"], "source": "gitlab"}


def gitlab_record(rec):
    """The output line of a record whose repository is on a GitLab."""
    since, m = rec.get("since") or "", MR_URL.match(rec.get("pr_url") or "")
    if m:
        out = merge_request(m.group(1), m.group(2), since, iid=int(m.group(3)))
        out.pop("pr_url", None)
        return out
    if rec.get("fix_branch") and not rec.get("fork_repo"):
        return {"state": "unknown", "source": "gitlab", "error": "no fork_repo given"}
    out = merge_request(rec["host"], rec["repo"], since, branch=rec["fix_branch"], fork=rec["fork_repo"]) if rec.get("fix_branch") else None
    if out:
        if "pr_url" in out:
            out["new_pr_url"] = out.pop("pr_url")
        return out
    out = {"state": "none", "source": "gitlab"}
    if rec.get("fix_branch"):
        p = subprocess.run(["git", "ls-remote", "--heads", f"https://{rec['host']}/{rec['fork_repo']}.git", rec["fix_branch"]],
                           capture_output=True, text=True, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
        out["pushed"] = "unknown" if p.returncode else bool(p.stdout.strip())
        if p.returncode:
            out["error"] = (p.stderr.strip().splitlines() or ["git ls-remote failed"])[-1][:160]
    return out


def main():
    ap = argparse.ArgumentParser(description="Read-only PR status for status-board records (records on stdin).")
    ap.add_argument("--ignore-bots", default="", help="comma-separated bot logins without the [bot] suffix")
    ap.add_argument("--quiet", action="store_true", help="no progress line on stderr every 10 s")
    args = ap.parse_args()
    BOTS.update(b.strip() for b in args.ignore_bots.split(",") if b.strip())
    recs, at, start = json.load(sys.stdin), [0, ""], time.monotonic()

    def beat():
        while True:
            time.sleep(10)
            sys.stderr.write(f"... pr_status: {at[0]}/{len(recs)} records, now {at[1]}, {time.monotonic() - start:.0f} s\n")
            sys.stderr.flush()
    if not args.quiet:
        threading.Thread(target=beat, daemon=True).start()
    for n, rec in enumerate(recs):
        at[:] = n, rec["id"]
        out = {"id": rec["id"]}
        url = rec.get("pr_url") or ""
        if MR_URL.match(url) or rec.get("host") not in (None, "", "github.com"):
            print(json.dumps({**out, **gitlab_record(rec)}, separators=(",", ":")), flush=True)
            continue
        if not re.search(r"/pull/\d+", url) and rec.get("fix_branch"):
            # one incomplete record must not cost the others their line
            url, err = find_pr(rec["repo"], rec["fix_branch"], rec.get("fork_repo") or "") if rec.get("repo") else (None, "no repo given")
            if err:
                print(json.dumps(out | {"state": "unknown", "error": err}, separators=(",", ":")), flush=True)
                continue
            if url:
                out["new_pr_url"] = url
        m = re.search(r"github\.com/([^/]+/[^/]+)/pull/(\d+)", url)
        if not m:
            out["state"] = "none"
            if rec.get("fix_branch"):
                err = "no fork_repo given"
                if rec.get("fork_repo"):
                    _, err = gh(f"repos/{rec['fork_repo']}/branches/{rec['fix_branch']}")
                out["pushed"] = True if err is None else False if "HTTP 404" in err else "unknown"
                if out["pushed"] == "unknown":
                    out["error"] = err
        else:
            repo, num = m.group(1), int(m.group(2))
            out["pr"] = f"{repo}#{num}"
            since = rec.get("since") or ""
            data, err = full(repo, num, since)
            out.update(data if data else fallback(repo, num, since))
        print(json.dumps(out, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
