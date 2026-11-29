#!/usr/bin/env python3
"""Read-only PR status for status-board records (used by the flaky-kb-board-refresh skill).

stdin: JSON array of records, each {"id", "repo", "pr_url"?, "fix_branch"?}.
stdout: one compact JSON line per record:
  {"id", "pr", "state": open|closed|merged|none, "draft", "head",
   "checks": {"success": n, "failure": n, "pending": n} | "unknown" | "none",
   "others": [{"user", "kind", "at", "state"?}], "source": api|search, "error"?}

Full API (checks, reviews, comments) works only for repositories attached to
the session; otherwise it falls back to the search API (state, comment count)
plus `git ls-remote` (head SHA), and checks are "unknown".
Standard library only; needs `gh` and `git`.
"""
import json
import re
import subprocess
import sys

DONE = {"success", "neutral", "skipped"}
FAILED = {"failure", "timed_out", "cancelled", "action_required", "startup_failure", "stale"}


def gh(path, *args):
    """Return (data, None) or (None, error message)."""
    p = subprocess.run(["gh", "api", "-X", "GET", path, *args], capture_output=True, text=True)
    if p.returncode:
        msg = (p.stderr or p.stdout).strip().splitlines()
        return None, msg[-1][:160] if msg else "gh failed"
    return json.loads(p.stdout or "null"), None


def others(pr_author, items, kind):
    out = []
    for it in items or []:
        user = (it.get("user") or {}).get("login", "")
        if not user or user == pr_author or user.endswith("[bot]"):
            continue
        row = {"user": user, "kind": kind, "at": it.get("submitted_at") or it.get("created_at")}
        if it.get("state"):
            row["state"] = it["state"]
        out.append(row)
    return out


def checks(repo, sha):
    runs, err = gh(f"repos/{repo}/commits/{sha}/check-runs", "-f", "per_page=100")
    if err:
        return "unknown"
    c = {"success": 0, "failure": 0, "pending": 0}
    for r in runs.get("check_runs", []):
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


def full(repo, num):
    pr, err = gh(f"repos/{repo}/pulls/{num}")
    if err:
        return None, err
    state = "merged" if pr.get("merged") else pr["state"]
    author = pr["user"]["login"]
    rev, _ = gh(f"repos/{repo}/pulls/{num}/reviews", "-f", "per_page=100")
    com, _ = gh(f"repos/{repo}/issues/{num}/comments", "-f", "per_page=100")
    rcom, _ = gh(f"repos/{repo}/pulls/{num}/comments", "-f", "per_page=100")
    return {
        "state": state, "draft": pr.get("draft", False), "head": pr["head"]["sha"][:10],
        "checks": checks(repo, pr["head"]["sha"]) if state == "open" else "n/a",
        "others": others(author, rev, "review") + others(author, com, "comment") + others(author, rcom, "line-comment"),
        "source": "api",
    }, None


def fallback(repo, num):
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
        "checks": "unknown", "comments": item.get("comments", 0), "updated": item.get("updated_at"),
        "source": "search",
    }


def find_pr(repo, branch):
    res, _ = gh("search/issues", "-f", f"q=repo:{repo} is:pr head:{branch}")
    items = (res or {}).get("items", [])
    return items[0]["html_url"] if items else None


def main():
    for rec in json.load(sys.stdin):
        out = {"id": rec["id"]}
        url = rec.get("pr_url") or ""
        if not re.search(r"/pull/\d+", url) and rec.get("fix_branch"):
            url = find_pr(rec["repo"], rec["fix_branch"]) or ""
            if url:
                out["new_pr_url"] = url
        m = re.search(r"github\.com/([^/]+/[^/]+)/pull/(\d+)", url)
        if not m:
            out["state"] = "none"
        else:
            repo, num = m.group(1), int(m.group(2))
            out["pr"] = f"{repo}#{num}"
            data, err = full(repo, num)
            out.update(data if data else fallback(repo, num))
        print(json.dumps(out, separators=(",", ":")))


if __name__ == "__main__":
    main()
