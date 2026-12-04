#!/usr/bin/env python3
"""Deterministic flaky-test backlog builder for symfony/* GitHub Actions (default: symfony/symfony).

Other repositories use their own state directory (--dir) whose scan.json sets "repo" and,
optionally, a "parser" block (see PARSER_OPTIONS); without them the symfony/symfony behaviour is unchanged.

Pipeline (each step reads/writes files under --dir, so any agent can resume; derived files go to the
git-ignored <dir>/out/, inputs and manual.json are committed):

  collect      gh API  -> cache/runs, cache/jobs, cache/logs   (needs `gh` with repo read access)
  ingest-mcp   GitHub MCP JSON dumps -> same cache             (for agents that only have MCP tools)
  parse        cache/logs -> failures.jsonl + runs.jsonl       (pure, offline; keeps records of jobs not in cache;
                                                               never reads the backlog)
  classify     failures.jsonl + manual.json -> out/backlog.json + out/STAMP   (offline; --repo checks fixes)
  link         `gh api search/issues` -> manual.json links (cached in cache/search)
  report       out/backlog.json -> out/BACKLOG.md              (pure, offline)
  resolve      UNATTRIBUTED jobs: tail -> annotations -> full log -> none (RESOLVE.md)
  candidates   out/backlog.json -> out/candidates/*.md + README.md (one brief per open flaky candidate)
  annotate     manual fields -> manual.json (+ out/backlog.json)
  seen         "run already classified? / error already seen? / already fixed?" lookups
  backfill     fixed_by from "fixed by #NNNN" notes (needs --repo, an upstream clone)
  all          parse + classify + report + candidates
  rebuild-check  out/backlog.json == what the committed inputs alone give (temp dir)?
Readers of out/backlog.json re-classify first when out/STAMP (hash of the inputs + this script) is stale.

Determinism: no wall-clock in outputs, every list is sorted, the time window is
an explicit --since/--until, and network results are cached on disk, so the same
cache always produces byte-identical failures.jsonl and out/ files.
Stdlib only (Python >= 3.9).
"""
from __future__ import annotations

import argparse
import glob
import gzip
import json
import os
import re
import subprocess
import sys
import time

DEFAULT_REPO = "symfony/symfony"
REPO = DEFAULT_REPO  # overridden by scan.json "repo"
# Per-repository options, read from scan.json "parser" (all off by default = symfony/symfony behaviour):
#   parsers              log formats to read, from PARSERS (default DEFAULT_PARSERS; see parse_log)
#   <parser name>        {options} of one parser, e.g. "phpunit": {"data_set_in_key": true}
#   data_set_in_key      phpunit: append '@<data set name>' to the test key (maker tests share testExecute)
#   ignore_key_prefixes  phpunit: test classes to ignore, e.g. nested PHPUnit output of a generated app ("App\\")
#   nested_excerpt       phpunit: detail line prefix that wraps a nested PHPUnit run: use the nested error as excerpt
#   ci_errors            turns on the ci_error parser: jobs with no other record use their `##[error]` annotations
#   infra                infra: extra [regex, label] rules
#   real_patterns / flaky_patterns   classify: extra [regex, label] rules, appended to the built-in lists
#   pr_commit_identity / same_commit_rule / single_job_real_commits / single_job_real_jobs   classify (see classify)
#   mass_failure_min_tests   classify: default 5, 0 = off (see classify)
#   test_paths           candidates: [[class prefix, directory]] to map a test class to its file (default src/<class>.php)
#   component_regex      candidates: regex on the key whose group 1 names the component in candidate file names
# The flat phpunit/infra keys are kept for existing scan.json files; a parser sub-block overrides them.
PARSER_OPTIONS = ("parsers", "data_set_in_key", "ignore_key_prefixes", "nested_excerpt", "ci_errors", "infra",
                  "real_patterns", "flaky_patterns", "test_paths", "component_regex",
                  "pr_commit_identity", "same_commit_rule", "single_job_real_commits", "single_job_real_jobs",
                  "series_min_runs", "recurrence_min_hours", "maintained_branches_regex", "mass_failure_min_tests")
DEFAULT_MAINTAINED = r"^(main|master|\d+\.(\d+|x))$"  # release / maintained branches (7.4, 1.x, 3.x, main)
CFG = {}
WORKFLOWS = ["unit-tests.yml", "integration-tests.yml", "windows.yml"]
# Manual fields (set with annotate/link/backfill; stored in manual.json and copied into backlog.json by classify).
MANUAL_FIELDS = ("status", "owner", "notes", "classification_override", "fixed_by", "board")
MANUAL_DEFAULTS = {"status": "new", "fixed_by": {}}
# manual.json (one object per entry id, defaults left out): MANUAL_FIELDS + search links + fix_check.regressed_runs
# (regressed runs need an upstream clone to recompute; open_branches is recomputed by every classify).
MANUAL_KEYS = MANUAL_FIELDS + ("links",)
MANUAL_KEY_DEFAULTS = {**MANUAL_DEFAULTS, "links": []}
STATUSES = ("new", "triaged", "reported", "fix-proposed", "fixed", "regressed", "wontfix", "not-flaky")
OPEN_STATUSES = ("new", "triaged", "regressed")
# kinds whose excerpt is noise (log tails, timings): one signature per key
CONSTANT_SIG_KINDS = ("unattributed", "timeout", "infra", "setup")

ANSI = re.compile(r"\x1b\[[0-9;]*m|\[[0-9;]*m")
TS = re.compile(r"^\ufeff?\d{4}-\d\d-\d\dT[\d:.]+Z ")
NUMBERED = re.compile(r"^(\d+)\) (\S.*)$")
TEST_ID = re.compile(r"^(?P<cls>[A-Za-z_\\][\w\\]+)::(?P<meth>\w+)")
KO = re.compile(r"KO (src[\\/][\w\\/]+)")
TIMEOUT_COMPONENT = re.compile(r"^Timeout (src[\\/][\w\\/]+)")
FATAL = re.compile(r"(?:PHP )?Fatal error: +(.*)")
# CI infrastructure failures (composer downloads): flaky by nature, not a test problem
INFRA_KEYS = [
    (r"is a corrupted zip archive", "INFRA composer: corrupted (0-byte) dist download"),
    (r"(?:Failed to connect to|Could not resolve host:?) \S*packagist|packagist\S* port 443 after \d+ ms: Timeout", "INFRA composer: packagist network timeout"),
    (r"is not a valid zip archive", "INFRA composer: corrupted dist download (not a valid zip archive)"),
    (r"Error \d{3} downloading packages from jsDelivr|returned for \"https://cdn\.jsdelivr\.net", "INFRA importmap: jsDelivr CDN error"),
]
INFRA = re.compile("|".join(f"(?:{p})" for p, _ in INFRA_KEYS))
SECTION = re.compile(r"^(?:There (?:was|were) \d+|\d+ tests? triggered \d+(?: PHPUnit)?) (failures?|errors?|deprecations?|notices?|risky tests?|warnings?|skipped tests?|incomplete tests?):")
IGNORED_SECTIONS = ("skipped test", "incomplete test")  # PHPUnit -v lists them; they are not failures
DATA_SET = re.compile(r' with data set (?:"((?:[^"\\]|\\.)*)"|#(\d+))')
DATA_PROVIDER = re.compile(r"The data provider specified for (?P<cls>[\w\\]+)::(?P<meth>\w+) is invalid")
CI_ERROR = re.compile(r"^##\[error\](.*)")
# CI step failures before/outside the test runner (setup, toolchain): one key per cause, constant signature.
# Classified by the normal rules (usually "real": they hit every job of a commit).
STEP_KEYS = [
    (r"Your requirements could not be resolved to an installable set of packages", "STEP composer: requirements could not be resolved"),
    (r"Playwright does not support (\w+) on (\S+)", "STEP playwright: browser not supported on the runner image"),
    (r"(?:^|: )(\S+): command not found", "STEP shell: command not found"),
]
STEP = re.compile("|".join(f"(?:{p})" for p, _ in STEP_KEYS))
# Playwright list reporter: "  1) [project] › path/to.spec.ts:12:5 › describe › title" (indented, unlike PHPUnit)
# The list reporter may pad a failure header with a "────" rule up to the terminal width: not part of the title.
PW_FAIL = re.compile(r"^ {2}\d+\) \[(?P<proj>[^\]]+)\] › (?P<file>\S+?):\d+:\d+ › (?P<title>.+?)(?:\s+─+)?\s*$")
PW_ERROR = re.compile(r"^\s+(?:Error|\w+Error|\w+Exception)(?: \[[\w-]+\])?: \S")
PW_SUMMARY = re.compile(r"^ {2}\d+ (failed|flaky|interrupted|did not run)$")
PW_SUMMARY_ITEM = re.compile(r"^ {4}\[(?P<proj>[^\]]+)\] › (?P<file>\S+?):\d+:\d+ › (?P<title>.+?)\s*$")
# pnpm recursive run header: "##[group]@symfony/ux-turbo@3.7.0 : test:browser src/Turbo/assets"
PNPM_GROUP = re.compile(r"^(?:##\[group\])?@?[\w./-]+@\S+ : [\w:.-]+ (src/\S+)")
# Vitest: " FAIL  [|project|] test/unit/foo.test.ts > suite > name"
VITEST_FAIL = re.compile(r"^ ?FAIL +(?:\|[^|]+\| )?(?P<file>\S+\.(?:[cm]?[jt]sx?)) > (?P<title>.+?)\s*$")
VITEST_ERROR = re.compile(r"^\s*(?:AssertionError|Error|TypeError|ReferenceError|\w+Error)(?: \[[\w-]+\])?: \S")

# Deterministic classification rules (first match wins). Edit/extend here, then re-run `all`.
REAL_PATTERNS = [
    (r"cannot extend final class", "dependency made a parent class final"),
    (r"is deprecated|deprecation", "deprecation triggered (usually a dependency release)"),
    (r"Class \"?[\w\\]+\"? not found|Call to undefined method", "API break / missing class"),
]
FLAKY_PATTERNS = [
    (r"Idle timeout reached|timed out|Timeout src|Maximum execution time", "timeout"),
    (r"localhost:\d+|127\.0\.0\.1:\d+|Connection refused|Could not connect|Address already in use", "network/port"),
    (r"Could not (set up|count|send|get|ack|reject)", "external service / transport race"),
    (r"filemtime|touch\(|is not fresh|false is true", "filesystem timing"),
    (r"two arrays are identical|actual size \d+ matches expected size", "ordering / leftover state"),
]
DEFAULT_INFRA_KEYS, DEFAULT_REAL_PATTERNS, DEFAULT_FLAKY_PATTERNS = tuple(INFRA_KEYS), tuple(REAL_PATTERNS), tuple(FLAKY_PATTERNS)
# Playwright summary statuses: a test listed under "N flaky" failed, then passed on retry.
RETRIED_REASON = "passed on Playwright retry (listed as flaky)"


# ---------------------------------------------------------------- helpers
def p(args, *parts):
    return os.path.join(args.dir, *parts)


def outp(args, *parts):
    """Derived files (backlog.json, BACKLOG.md, candidates/): git-ignored <dir>/out/, rebuilt from the inputs."""
    return p(args, "out", *parts)


STAMP_INPUTS = ("failures.jsonl", "runs.jsonl", "allruns.jsonl", "scan.json", "manual.json")
LEGACY_DERIVED = ("backlog.json", "BACKLOG.md", "candidates")


def inputs_hash(args):
    """sha1 of the inputs of out/backlog.json and of this script (a code change can change the classification)."""
    import hashlib
    h = hashlib.sha1()
    for path in [p(args, n) for n in STAMP_INPUTS] + [os.path.abspath(__file__)]:
        h.update(os.path.basename(path).encode() + b"\0")
        if os.path.exists(path):
            with open(path, "rb") as f:
                h.update(f.read())
        h.update(b"\0")
    return h.hexdigest()


def write_stamp(args):
    os.makedirs(outp(args), exist_ok=True)
    with open(outp(args, "STAMP"), "w", encoding="utf-8") as f:
        f.write(inputs_hash(args) + "\n")


def ensure_out(args):
    """Re-classify when out/backlog.json is missing or older than the inputs (STAMP differs)."""
    try:
        with open(outp(args, "STAMP"), encoding="utf-8") as f:
            fresh = f.read().strip() == inputs_hash(args) and os.path.exists(outp(args, "backlog.json"))
    except OSError:
        fresh = False
    if not fresh:
        print("out/ is missing or older than the inputs: running classify first", file=sys.stderr)
        cmd_classify(argparse.Namespace(**{**vars(args), "repo": None}))


def jdump(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, sort_keys=True, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def jload(path, default=None):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def gh(*argv, raw=False):
    cmd = ["gh", "api", *argv]
    for attempt in range(4):
        r = subprocess.run(cmd, capture_output=True, text=not raw)
        if r.returncode == 0:
            return r.stdout
        err = r.stderr if not raw else r.stderr.decode(errors="replace")
        if "rate limit" in err.lower() or "502" in err or "503" in err:
            time.sleep(10 * (attempt + 1))
            continue
        raise RuntimeError(f"{' '.join(cmd)} failed: {err.strip()[:300]}")
    raise RuntimeError(f"{' '.join(cmd)} failed after retries")


def clean(line):
    return ANSI.sub("", TS.sub("", line.rstrip("\r\n")))


SIG_RULES = [
    (re.compile(r"https?://[^\s\"']+"), "<url>"),
    (re.compile(r"\b[A-Za-z]:\\[^\s\"'():]*|(?<![\w\\.])/(?:[\w.\-]+/)+[\w.\-]*"), "<path>"),
    (re.compile(r"\b(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}\b"), "<hex>"),
    (re.compile(r"\b0x[0-9a-fA-F]+\b"), "<hex>"),
    (re.compile(r"\b\d+(?:\.\d+)?\s?(?:ms|s|sec|seconds?|minutes?)\b"), "<dur>"),
    (re.compile(r":\d{2,5}\b"), ":<port>"),
    (re.compile(r"#\d+"), "#<n>"),
    (re.compile(r"\d+(?:\.\d+)?"), "<n>"),
    (re.compile(r"\s+"), " "),
]


def normalise(text):
    for rx, sub_ in SIG_RULES:
        text = rx.sub(sub_, text)
    return text.strip()


def sig_of(kind, excerpt):
    """Error signature: sha1 of the normalised excerpt (constant for noisy kinds)."""
    import hashlib
    basis = kind if kind in CONSTANT_SIG_KINDS else normalise(excerpt or "")
    return hashlib.sha1(basis.encode("utf-8")).hexdigest()[:8]


def branch_version(b):
    m = re.match(r"^(\d+)\.(\d+)$", b or "")
    return (int(m.group(1)), int(m.group(2))) if m else (99, 99)  # 8.x / main: newest


def job_url(run_id, job_id):
    return f"https://github.com/{REPO}/actions/runs/{run_id}/job/{job_id}"


def load_ledger(args):
    path = p(args, "runs.jsonl")
    if not os.path.exists(path):
        return {}
    return {r["run_id"]: r for r in (json.loads(l) for l in open(path, encoding="utf-8") if l.strip())}


def short_job(name):
    return name.replace("Unit Tests ", "unit ").strip()


def run_url(run_id):
    return f"https://github.com/{REPO}/actions/runs/{run_id}"


def run_branch(r):
    """Branch recorded for a run. A pull_request run's head_branch is the contributor's branch, which can be
    named like a maintained branch (`7.4`) in a fork: record it as `<head owner>:<head_branch>` (the PR head
    label, never matched by `maintained_branches_regex`, unique per fork). Push runs keep head_branch."""
    b = r.get("head_branch", r.get("branch", "")) or ""
    if r.get("event") != "pull_request" or ":" in b:
        return b
    owner = ((r.get("head_repository") or {}).get("owner") or {}).get("login") or r.get("head_owner")
    return f"{owner}:{b}" if owner else b


def pr_base(args, label, created_at=""):
    """Base branch of the PR whose head label is `label` (`owner:branch`), via `pulls?head=` (fork PR runs
    have an empty `pull_requests`). Cached in cache/prs/. When the label was reused, the latest PR opened
    before the run wins. None when unknown."""
    if ":" not in (label or ""):
        return None
    path = p(args, "cache", "prs", re.sub(r"[^\w.-]", "_", label) + ".json")
    prs = jload(path)
    if prs is None:
        try:
            out = gh("-X", "GET", f"repos/{REPO}/pulls", "-f", "state=all", "-f", f"head={label}",
                     "-f", "per_page=100", "--jq", ".[] | {number, base: .base.ref, created_at} | tojson")
            prs = sorted((json.loads(x) for x in out.splitlines() if x.strip()), key=lambda x: x["created_at"])
        except RuntimeError as e:
            print(f"  ! pr base {label}: {scrub(str(e))[:200]}", file=sys.stderr)
            return None
        jdump(path, prs)
    before = [x for x in prs if not created_at or x["created_at"] <= created_at] or prs
    return before[-1]["base"] if before else None


def skip_run(args, r):
    """Out of scope: a push run on a skipped branch, or a pull_request run whose PR targets one."""
    if r.get("event") == "pull_request":
        return r.get("base") in args.skip_branches if r.get("base") else False
    return r.get("head_branch", r.get("branch")) in args.skip_branches


def add_base(args, r):
    if r.get("event") == "pull_request":
        r["base"] = pr_base(args, run_branch(r), r.get("created_at", ""))
    return r


def save_run(args, r):
    extra = {"base": r["base"]} if r.get("base") else {}
    jdump(p(args, "cache", "runs", f"{r['id']}.json"), {
        **extra,
        "id": r["id"],
        "workflow": os.path.basename(r.get("path") or r.get("workflow") or r.get("name", "")),
        "name": r.get("name", ""),
        "branch": run_branch(r),
        "event": r.get("event", ""),
        "sha": (r.get("head_sha") or r.get("sha") or "")[:10],
        "created_at": r.get("created_at", ""),
        "title": (r.get("display_title") or r.get("title") or "")[:120],
        "conclusion": r.get("conclusion", ""),
    })


def log_file(args, job_id):
    """Cached log path: cache/logs/<job>.log.gz (full logs) or <job>.log (older plain copies); None if absent."""
    for ext in (".log.gz", ".log"):
        path = p(args, "cache", "logs", f"{job_id}{ext}")
        if os.path.exists(path):
            return path
    return None


def read_log(args, job_id):
    path = log_file(args, job_id)
    if not path:
        return ""
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8", errors="replace") as f:
        return f.read()


def save_job(args, run_id, job_id, name, content, original_lines=None):
    """Store a job log (gzip); keep the longest copy if one already exists."""
    log_path = p(args, "cache", "logs", f"{job_id}.log.gz")
    lines = content.count("\n") + 1
    meta_path = p(args, "cache", "jobs", f"{job_id}.json")
    old = jload(meta_path)
    if old and old.get("log_lines", 0) >= lines:
        return
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    with gzip.open(log_path + ".tmp", "wt", encoding="utf-8") as f:
        f.write(content)
    os.replace(log_path + ".tmp", log_path)
    plain = p(args, "cache", "logs", f"{job_id}.log")
    if os.path.exists(plain):
        os.remove(plain)
    jdump(meta_path, {
        "id": int(job_id), "run_id": int(run_id), "name": name, "log_lines": lines,
        "truncated": bool(original_lines and original_lines > lines),
        "original_lines": original_lines or lines,
    })


# ---------------------------------------------------------------- collect (gh)
_calls = [0]


def throttle(every=25, floor=200):
    """Every `every` runs, check the core REST quota and sleep until reset when it is low."""
    _calls[0] += 1
    if _calls[0] % every:
        return
    try:
        core = json.loads(gh("rate_limit", "--jq", ".resources.core"))
    except (RuntimeError, ValueError):
        return
    if core.get("remaining", floor) < floor:
        wait = max(0, int(core.get("reset", 0)) - int(time.time())) + 5
        print(f"rate limit: {core.get('remaining')} left, sleeping {wait}s", file=sys.stderr)
        time.sleep(wait)


def progress(args, line):
    path = p(args, "cache", "collect-progress.log")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(time.strftime("%H:%M:%S ") + line + "\n")


def collect_reruns(args, window, ledger):
    """Runs that passed only after a re-run (conclusion success, run_attempt > 1): fetch the failed jobs of
    the earlier attempts. Their runs.jsonl row keeps conclusion "success" = passed on re-run, same commit."""
    for wf in args.workflows:
        for event in args.events:
            out = gh("-X", "GET", f"repos/{REPO}/actions/workflows/{wf}/runs",
                     "-f", f"event={event}", "-f", "status=success", "-f", f"created={window}",
                     "-f", "per_page=100", "--paginate", "--jq", ".workflow_runs[] | select(.run_attempt > 1) | tojson")
            runs = [json.loads(x) for x in out.splitlines() if x.strip()]
            runs = [add_base(args, r) for r in runs if not args.branches or r["head_branch"] in args.branches]
            runs = [r for r in runs if not skip_run(args, r)]
            print(f"{wf} {event}: {len(runs)} runs green after a re-run in {window}", file=sys.stderr)
            for r in sorted(runs, key=lambda r: r["id"]):
                if (r["id"] in ledger or os.path.exists(p(args, "cache", "runs", f"{r['id']}.json"))) and not args.force:
                    continue
                got, errors = 0, 0
                for attempt in range(1, r["run_attempt"]):
                    throttle()
                    try:
                        jobs_out = gh(f"repos/{REPO}/actions/runs/{r['id']}/attempts/{attempt}/jobs?per_page=100",
                                      "--paginate", "--jq", ".jobs[] | tojson")
                    except RuntimeError as e:  # jobs endpoint failing on every retry: skip this attempt
                        print(f"  ! run {r['id']} attempt {attempt}: jobs not listed, skipped: {scrub(str(e))[:200]}", file=sys.stderr)
                        errors += 1
                        continue
                    for j in (json.loads(x) for x in jobs_out.splitlines() if x.strip()):
                        if j.get("conclusion") != "failure" or (log_file(args, j["id"]) and not args.refresh):
                            continue
                        try:
                            log = gh(f"repos/{REPO}/actions/jobs/{j['id']}/logs")
                        except RuntimeError as e:
                            print(f"  ! job {j['id']}: {scrub(str(e))[:300]}", file=sys.stderr)
                            errors += 1
                            continue
                        save_job(args, r["id"], j["id"], j["name"], log)
                        got += 1
                save_run(args, r)
                progress(args, f"{r['created_at'][:10]} {wf} {run_branch(r)} rerun {r['id']} "
                               f"(attempt {r['run_attempt']}): {got} logs, {errors} errors")


ALLRUN_FIELDS = ("run_id", "workflow", "event", "branch", "sha", "created_at", "conclusion", "run_attempt")
# + "base" (PR base branch) on pull_request rows only


def load_allruns(args):
    path = p(args, "allruns.jsonl")
    if not os.path.exists(path):
        return {}
    return {r["run_id"]: r for r in (json.loads(l) for l in open(path, encoding="utf-8") if l.strip())}


def collect_all_runs(args):
    """Every completed run of the window, green ones included (no logs) -> allruns.jsonl.
    Listed 7 days at a time: the runs API returns at most 1000 results per query."""
    import datetime as dt
    rows = load_allruns(args)
    day, last = dt.date.fromisoformat(args.since), dt.date.fromisoformat(args.until)
    while day <= last:
        end = min(last, day + dt.timedelta(days=6))
        for wf in args.workflows:
            for event in args.events:
                out = gh("-X", "GET", f"repos/{REPO}/actions/workflows/{wf}/runs", "-f", f"event={event}",
                         "-f", "status=completed", "-f", f"created={day}..{end}", "-f", "per_page=100", "--paginate",
                         "--jq", ".workflow_runs[] | {run_id: .id, workflow: .path, event, branch: .head_branch,"
                                 " sha: .head_sha[0:10], created_at, conclusion, run_attempt,"
                                 " head_owner: .head_repository.owner.login} | tojson")
                n = 0
                for r in (json.loads(x) for x in out.splitlines() if x.strip()):
                    add_base(args, r)
                    if skip_run(args, r):
                        continue
                    r["branch"] = run_branch(r)
                    r["workflow"] = os.path.basename(r["workflow"] or wf)
                    rows[r["run_id"]] = {k: r.get(k) for k in ALLRUN_FIELDS}
                    if r.get("base"):
                        rows[r["run_id"]]["base"] = r["base"]
                    n += 1
                progress(args, f"all-runs {day}..{end} {wf} {event}: {n} runs")
        day = end + dt.timedelta(days=1)
    with open(p(args, "allruns.jsonl"), "w", encoding="utf-8") as f:
        for rid in sorted(rows):
            f.write(json.dumps(rows[rid], sort_keys=True) + "\n")
    print(f"all-runs: {len(rows)} runs in allruns.jsonl", file=sys.stderr)


def cmd_collect(args):
    window = f"{args.since}..{args.until}"
    ledger = load_ledger(args)
    if args.all_runs:
        return collect_all_runs(args)
    if args.reruns:
        return collect_reruns(args, window, ledger)
    for wf in args.workflows:
        for event in args.events:
            out = gh("-X", "GET", f"repos/{REPO}/actions/workflows/{wf}/runs",
                     "-f", f"event={event}", "-f", "status=failure", "-f", f"created={window}",
                     "-f", "per_page=100", "--paginate", "--jq", ".workflow_runs[] | tojson")
            runs = [json.loads(x) for x in out.splitlines() if x.strip()]
            if args.branches:
                runs = [r for r in runs if r["head_branch"] in args.branches]
            runs = [r for r in (add_base(args, r) for r in runs) if not skip_run(args, r)]
            print(f"{wf} {event}: {len(runs)} failed runs in {window}", file=sys.stderr)
            for r in sorted(runs, key=lambda r: r["id"]):
                if r["id"] in ledger and not args.force:  # already processed (runs.jsonl)
                    continue
                if os.path.exists(p(args, "cache", "runs", f"{r['id']}.json")) and not args.refresh:
                    continue  # fetched by an interrupted earlier collect; `parse` adds it to runs.jsonl
                throttle()
                try:
                    jobs_out = gh(f"repos/{REPO}/actions/runs/{r['id']}/jobs?filter=latest&per_page=100",
                                  "--paginate", "--jq", ".jobs[] | tojson")
                except RuntimeError as e:  # e.g. a run whose jobs endpoint answers 502 on every retry: skip it
                    print(f"  ! run {r['id']} {wf}: jobs not listed, skipped: {scrub(str(e))[:200]}", file=sys.stderr)
                    continue
                got, errors = 0, 0
                for j in (json.loads(x) for x in jobs_out.splitlines() if x.strip()):
                    if j.get("conclusion") != "failure":
                        continue
                    if log_file(args, j["id"]) and not args.refresh:
                        continue
                    try:
                        log = gh(f"repos/{REPO}/actions/jobs/{j['id']}/logs")
                    except RuntimeError as e:  # logs expired / proxy blocked
                        print(f"  ! job {j['id']}: {scrub(str(e))[:300]}", file=sys.stderr)
                        errors += 1
                        continue
                    save_job(args, r["id"], j["id"], j["name"], log)
                    got += 1
                save_run(args, r)  # last: marks the run as fetched
                progress(args, f"{r['created_at'][:10]} {wf} {run_branch(r)} run {r['id']}: {got} logs, {errors} errors")


# ---------------------------------------------------------------- ingest (MCP dumps)
def cmd_ingest_mcp(args):
    """Accept raw JSON returned by GitHub MCP `actions_list list_workflow_runs`
    and `get_job_logs failed_only=true return_content=true` (as saved to files).
    Runs already in runs.jsonl are skipped unless --force."""
    files = sorted({f for pat in args.files for f in glob.glob(pat)})
    ledger = load_ledger(args)
    listed, new_runs, njobs, skipped = set(), set(), 0, set()
    for f in files:
        try:
            d = jload(f)
        except (json.JSONDecodeError, UnicodeDecodeError):
            print(f"skip (not JSON): {f}", file=sys.stderr)
            continue
        if isinstance(d, dict) and "workflow_runs" in d:
            for r in d["workflow_runs"]:
                if r.get("conclusion") == "failure":
                    if r["id"] in ledger and not args.force:
                        skipped.add(r["id"])
                        continue
                    save_run(args, r)
                    listed.add(r["id"])
        elif isinstance(d, dict) and "logs" in d and "run_id" in d:
            if int(d["run_id"]) in ledger and not args.force:
                skipped.add(int(d["run_id"]))
                continue
            for j in d["logs"]:
                c = j.get("logs_content") or ""
                if c:
                    save_job(args, d["run_id"], j["job_id"], j["job_name"], c, j.get("original_length"))
                    new_runs.add(int(d["run_id"]))
                    njobs += 1
        elif isinstance(d, dict) and "job_id" in d and "logs_content" in d:  # single-job call
            if (args.run_id or 0) in ledger and not args.force:
                skipped.add(args.run_id)
                continue
            save_job(args, args.run_id or 0, d["job_id"], d.get("job_name", ""), d["logs_content"],
                     d.get("original_length"))
            new_runs.add(args.run_id or 0)
            njobs += 1
    print(f"ingested {len(new_runs)} new runs ({njobs} job logs), {len(listed)} failed runs listed; "
          f"skipped {len(skipped)} runs already in runs.jsonl; {len(files)} files", file=sys.stderr)


# ---------------------------------------------------------------- parse
# ---- one parser per log format. Each reads the whole log with its own state and returns
# (line index, record) pairs; parse_log() merges them in order of appearance (see merge_records).
def track_components(lines):
    """Component in effect at each line: PHPUnit `Testing src/…` / `Configuration: …/src/X/phpunit…`,
    or a pnpm recursive-run header `##[group]@pkg@ver : script src/X/assets`."""
    comps, component = [], None
    for line in lines:
        m = re.match(r"^Testing (src[\\/]\S+)", line) or re.search(r"Configuration: .*?(src[\\/][\w\\/]+?)[\\/]phpunit", line)
        if m:
            component = m.group(1).replace("\\", "/")
        m = PNPM_GROUP.match(line)
        if m:
            component = m.group(1).rstrip("/")
        comps.append(component)
    return comps


def parse_phpunit(lines, comps, opts):
    """PHPUnit result sections, fatals, `An error occurred inside PHPUnit.`, simple-phpunit `Timeout src/…`."""
    out, section = [], None
    for i, line in enumerate(lines):
        component = comps[i]
        if PNPM_GROUP.match(line):
            continue
        s = SECTION.match(line)
        if s:
            section = re.sub(r"s$", "", s.group(1)).replace("risky test", "risky")
            continue
        m = NUMBERED.match(line)
        if m and section:
            if section in IGNORED_SECTIONS:
                continue
            subject = m.group(2).strip()
            detail = next((x.strip() for x in lines[i + 1:i + 4] if x.strip()), "")
            t = TEST_ID.match(subject)
            dp = None if t else DATA_PROVIDER.match(detail)
            if dp:  # "1) Error" + "The data provider specified for X::m is invalid." + the cause
                t, detail = dp, next((x.strip() for x in lines[i + 2:i + 5] if x.strip()), detail)
            if t and any(t["cls"].startswith(px) for px in opts.get("ignore_key_prefixes", [])):
                continue
            if opts.get("nested_excerpt") and detail.startswith(opts["nested_excerpt"]):
                detail = nested_error(lines, i + 1) or detail
            if t:
                key = f"{t['cls']}::{t['meth']}"
                ds = DATA_SET.search(subject) if opts.get("data_set_in_key") and not dp else None
                if ds:
                    key += "@" + (ds.group(1) if ds.group(1) is not None else ds.group(2))
                kind = "deprecation" if section == "deprecation" else "test"
            else:  # e.g. "1) /path/vendor/x.php:96" deprecation sources
                key = re.sub(r"^.*?/vendor/", "vendor/", subject.replace("\\", "/"))
                key = re.sub(r"^.*?/src/Symfony/", "src/Symfony/", key)
                kind = "deprecation"
            out.append((i, {"key": key, "kind": kind, "section": section,
                            "excerpt": detail[:200], "component": component}))
            continue
        m = FATAL.search(line)
        if m and not line.startswith("PHP Fatal"):
            msg = re.sub(r" in [A-Z]:\\\S+| in /\S+", "", m.group(1)).strip()
            src = re.search(r"src[\\/]Symfony[\\/][\w\\/]+\.php", m.group(1))
            key = "FATAL " + (src.group(0).replace("\\", "/") if src else msg[:80])
            out.append((i, {"key": key, "kind": "fatal", "section": "fatal",
                            "excerpt": msg[:200], "component": component}))
            continue
        if INFRA.search(line):  # owned by parse_infra (kept here so such a line is not read as a PHPUnit line)
            continue
        if line.strip() == "An error occurred inside PHPUnit.":
            msg = next((x.strip() for x in lines[i + 1:i + 4] if x.startswith("Message:")), "Message: ?")
            obj = next((re.search(r"Object\(([\w\\]+Test)\)", x) for x in lines[i + 1:i + 40]
                        if re.search(r"Object\(([\w\\]+Test)\)", x)), None)
            meth = next((re.search(r"build(?:DataProviderTestSuite)?\(.*?'(test\w*)", x) for x in lines[i + 1:i + 40]
                         if re.search(r"build(?:DataProviderTestSuite)?\(.*?'(test\w*)", x)), None)
            key = "PHPUNIT-ERROR " + (obj.group(1) if obj else "?") + (f"::{meth.group(1)}" if meth else "")
            out.append((i, {"key": key, "kind": "phpunit-error", "section": "phpunit-error",
                            "excerpt": msg[:200], "component": component}))
            continue
        m = TIMEOUT_COMPONENT.match(line)
        if m:
            comp = m.group(1).replace("\\", "/")
            out.append((i, {"key": f"TIMEOUT {comp}", "kind": "timeout", "section": "timeout",
                            "excerpt": line[:200], "component": comp}))
    return out


def parse_playwright(lines, comps, opts):
    """Playwright list reporter. A test listed under `N flaky` in the summary passed on retry: kind `retried`."""
    out, status, summary = [], {}, None
    for i, line in enumerate(lines):
        if PNPM_GROUP.match(line):
            summary = None
            continue
        m = PW_FAIL.match(line)
        if m:
            key = js_test_key(comps[i], m["file"], m["title"])
            detail = next((x.strip() for x in lines[i + 1:i + 12] if PW_ERROR.match(x)), "")
            if not any(r["key"] == key for _, r in out):
                out.append((i, {"key": key, "kind": "test", "section": "playwright",
                                "excerpt": detail[:200], "component": comps[i]}))
            continue
        m = PW_SUMMARY.match(line)
        if m:
            summary = m.group(1)
            continue
        if summary:
            m = PW_SUMMARY_ITEM.match(line)
            if m:
                status[js_test_key(comps[i], m["file"], m["title"])] = summary
                continue
            summary = None
    for _, r in out:
        if status.get(r["key"]) == "flaky":
            r["kind"] = "retried"
    return out


def parse_vitest(lines, comps, opts):
    out = []
    for i, line in enumerate(lines):
        m = VITEST_FAIL.match(line)
        if m:
            key = js_test_key(comps[i], m["file"], m["title"])
            detail = next((x.strip() for x in lines[i + 1:i + 12] if VITEST_ERROR.match(x)), "")
            if not any(r["key"] == key for _, r in out):
                out.append((i, {"key": key, "kind": "test", "section": "vitest",
                                "excerpt": detail[:200], "component": comps[i]}))
    return out


def parse_step(lines, comps, opts):
    """CI step failures outside a test runner (STEP_KEYS): kind `setup`."""
    out = []
    for i, line in enumerate(lines):
        if STEP.search(line):
            key = next(k for pat, k in STEP_KEYS if re.search(pat, line))
            if not any(r["key"] == key for _, r in out):
                out.append((i, {"key": key, "kind": "setup", "section": "setup",
                                "excerpt": scrub(line.strip())[:200], "component": comps[i]}))
    return out


def parse_infra(lines, comps, opts):
    """CI infrastructure (INFRA_KEYS + scan.json infra): kind `infra`, one record per key."""
    out = []
    for i, line in enumerate(lines):
        if INFRA.search(line) and not SECTION.match(line):
            key = next(k for pat, k in INFRA_KEYS if re.search(pat, line))
            if not any(r["key"] == key for _, r in out):
                out.append((i, {"key": key, "kind": "infra", "section": "infra",
                                "excerpt": scrub(line.strip())[:200], "component": comps[i]}))
    return out


def parse_ci_error(lines, comps, opts):
    """Fallback for jobs with no other record: their `##[error]` annotations (PHPStan, setup steps)."""
    out = []
    for i, line in enumerate(lines):
        m = CI_ERROR.match(line)
        if m and not m.group(1).startswith("Process completed with exit code"):
            msg = re.sub(r"\s+", " ", m.group(1)).strip()
            if not any(r["excerpt"] == msg[:200] for _, r in out):
                out.append((i, {"key": "CI-ERROR " + msg[:100], "kind": "ci-error", "section": "ci-error",
                                "excerpt": msg[:200], "component": comps[-1] if comps else None}))
    return out


# name -> (function, its options in scan.json "parser"). Order breaks ties between records of one line.
PARSERS = {
    "phpunit": (parse_phpunit, ("data_set_in_key", "ignore_key_prefixes", "nested_excerpt")),
    "playwright": (parse_playwright, ()),
    "vitest": (parse_vitest, ()),
    "step": (parse_step, ()),
    "infra": (parse_infra, ("infra",)),
    "ci_error": (parse_ci_error, ()),
}
DEFAULT_PARSERS = ("phpunit", "infra")  # symfony/symfony; "ci_error" is also on when the legacy `ci_errors` is true


def enabled_parsers():
    names = CFG.get("parsers") or list(DEFAULT_PARSERS) + (["ci_error"] if CFG.get("ci_errors") else [])
    return [n for n in PARSERS if n in names]


def parser_opts(name):
    """Options of one parser: legacy flat keys of the "parser" block, overridden by its own sub-block."""
    flat = {k: CFG[k] for k in PARSERS[name][1] if k in CFG and not isinstance(CFG[k], dict)}
    sub = CFG.get(name)
    return {**flat, **(sub if isinstance(sub, dict) else {})}


def merge_records(pairs):
    """One job's records, ranked: test-level records explain the job; else a setup step; else infra.
    `ci-error` records only come from the fallback parser, run when nothing else was found."""
    found = [r for _, _, r in sorted(pairs, key=lambda x: (x[0], x[1]))]
    if any(f["kind"] not in ("infra", "setup") for f in found):  # packagist warnings also appear in jobs that fail for other reasons
        return [f for f in found if f["kind"] not in ("infra", "setup")]
    if any(f["kind"] == "setup" for f in found):  # a step failure explains the job; a download warning doesn't
        return [f for f in found if f["kind"] == "setup"]
    return found


def parse_log(text):
    """Return list of failure dicts found in one job log (order of appearance)."""
    lines = [clean(l) for l in text.splitlines()]
    comps = track_components(lines)
    names = enabled_parsers()
    pairs = []
    for rank, name in enumerate(n for n in names if n != "ci_error"):
        pairs += [(i, rank, r) for i, r in PARSERS[name][0](lines, comps, parser_opts(name))]
    found = merge_records(pairs)
    if not found and "ci_error" in names:
        found = [r for _, r in parse_ci_error(lines, comps, parser_opts("ci_error"))]
    return found, lines


def nested_error(lines, start, limit=600):
    """First error of a nested PHPUnit run printed inside a failure detail (MakerBundle runs the
    generated app's tests): the line after its first numbered entry, prefixed with `nested:`."""
    nested = False
    for k in range(start, min(len(lines), start + limit)):
        if SECTION.match(lines[k]):
            nested = not SECTION.match(lines[k]).group(1).startswith(("skipped", "incomplete"))
            continue
        if nested and NUMBERED.match(lines[k]):
            msg = next((x.strip() for x in lines[k + 1:k + 4] if x.strip()), "")
            return f"nested: {NUMBERED.match(lines[k]).group(2).strip()[:60]}: {msg}" if msg else None
        if k > start and NUMBERED.match(lines[k]) and not nested:
            return None  # next outer failure
    return None


def js_test_key(component, file, title):
    """Stable key for a JS test: package-relative file (without line:col) + describe/title path."""
    file = file.replace("\\", "/")
    if component and not file.startswith("src/"):
        file = f"{component}/{file}"
    return f"{file} › {title.strip()}"


def cmd_parse(args):
    out, cached_jobs = [], set()
    ledger = load_ledger(args)
    for meta_path in sorted(glob.glob(p(args, "cache", "jobs", "*.json"))):
        job = jload(meta_path)
        cached_jobs.add(job["id"])
        run = jload(p(args, "cache", "runs", f"{job['run_id']}.json"), {}) or {}
        if not run.get("branch") and job["run_id"] in ledger:
            # A log fetched by hand (save_job only) has no cache/runs file: take the run from runs.jsonl,
            # or every record of that job would be rewritten with branch "?" and no date.
            row = ledger[job["run_id"]]
            run = {**{k: row.get(k) for k in ("branch", "workflow", "event", "sha", "base") if row.get(k)},
                   "created_at": row.get("date") or "", **{k: v for k, v in run.items() if v}}
        failures, lines = parse_log(read_log(args, job["id"]))
        base = {"run_id": job["run_id"], "job_id": job["id"], "job": short_job(job["name"]),
                "branch": run.get("branch", "?"), "workflow": run.get("workflow", "?"),
                "event": run.get("event", "?"), "sha": run.get("sha", "?"),
                "date": (run.get("created_at") or "")[:10]}
        if run.get("base"):
            base["base"] = run["base"]
        if not failures:
            end = next((k for k, l in enumerate(lines) if "Process completed with exit code" in l), len(lines))
            tail = [l for l in lines[:end] if l.strip() and not l.startswith("##[")][-3:]
            reason = "log head truncated" if job.get("truncated") else "no numbered failure in log"
            hint = next((l for l in reversed(lines) if re.search(r"Remaining (direct|indirect) deprecation|Unsilenced", l)), "")
            failures = [{"key": f"UNATTRIBUTED {base['job']}", "kind": "unattributed", "section": reason,
                         "excerpt": (hint or " | ".join(tail))[:200], "component": None}]
        seen = set()
        for f_ in failures:
            ident = (f_["key"], f_["kind"])
            if ident in seen:  # PHPUnit repeats the same deprecation N times per job
                continue
            seen.add(ident)
            out.append({**base, **f_})
    # records of jobs whose log is not in this cache (older scans, other agents) are kept, and so are the
    # attributed records of a cached job that now parses as UNATTRIBUTED only (a shorter, tail-only log)
    old_path = p(args, "failures.jsonl")
    if os.path.exists(old_path):
        old = [json.loads(l) for l in open(old_path, encoding="utf-8") if l.strip()]
        new_kinds = {}
        for r in out:
            new_kinds.setdefault(r["job_id"], set()).add(r["kind"])
        out += [r for r in old if r["job_id"] not in cached_jobs
                or (new_kinds.get(r["job_id"]) == {"unattributed"} and r["kind"] != "unattributed")]
    # a job with attributed records (e.g. found later by `resolve`) drops its UNATTRIBUTED record
    attributed = {r["job_id"] for r in out if r["kind"] != "unattributed"}
    out = [r for r in out if r["kind"] != "unattributed" or r["job_id"] not in attributed]
    for r in out:
        r["sig"] = sig_of(r["kind"], r.get("excerpt", ""))
        r.pop("raw", None)  # the matched log line; dropped 2026-12-03 (unused, 8 of pr's 47 MB)
    out.sort(key=lambda r: (r["key"], r["sig"], r["run_id"], r["job_id"]))
    with open(old_path, "w", encoding="utf-8") as f:
        for r in out:
            f.write(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n")
    write_ledger(args, out)
    print(f"{len(out)} failure records ({len(cached_jobs)} jobs in cache)", file=sys.stderr)


def write_ledger(args, recs):
    """runs.jsonl: one line per processed run (a run with at least one parsed job log)."""
    ledger = load_ledger(args)
    runs = {}
    for meta_path in sorted(glob.glob(p(args, "cache", "jobs", "*.json"))):
        job = jload(meta_path)
        runs.setdefault(job["run_id"], {"failed": set(), "parsed": set(), "unattributed": set()})["failed"].add(job["id"])
    for r in recs:
        e = runs.setdefault(r["run_id"], {"failed": set(), "parsed": set(), "unattributed": set()})
        e["failed"].add(r["job_id"])
        e["unattributed" if r["kind"] == "unattributed" else "parsed"].add(r["job_id"])
    first = {}
    for r in recs:
        first.setdefault(r["run_id"], r)
    rows = []
    for rid in sorted(set(runs) | set(ledger)):
        old = ledger.get(rid, {})
        cached = jload(p(args, "cache", "runs", f"{rid}.json"), {}) or {}
        rec = first.get(rid, {})
        e = runs.get(rid, {"failed": set(), "parsed": set(), "unattributed": set()})
        pr_base_ = cached.get("base") or old.get("base") or rec.get("base")
        rows.append({
            **({"base": pr_base_} if pr_base_ else {}),
            "run_id": rid,
            "workflow": cached.get("workflow") or old.get("workflow") or rec.get("workflow", "?"),
            "event": cached.get("event") or old.get("event") or rec.get("event", "?"),
            "branch": cached.get("branch") or old.get("branch") or rec.get("branch", "?"),
            "sha": cached.get("sha") or old.get("sha") or rec.get("sha", "?"),
            "date": (cached.get("created_at") or "")[:10] or old.get("date") or rec.get("date", "?"),
            "conclusion": cached.get("conclusion") or old.get("conclusion") or "failure",
            "failed_job_ids": sorted(e["failed"] | set(old.get("failed_job_ids", []))),
            "parsed_job_ids": sorted(e["parsed"] | set(old.get("parsed_job_ids", []))),
            "unattributed_job_ids": sorted((e["unattributed"] | set(old.get("unattributed_job_ids", [])))
                                           - (e["parsed"] - e["unattributed"])),
        })
    with open(p(args, "runs.jsonl"), "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------- classify
def mass_reason(free, rules, manual=None):
    """Reason string when every occurrence is part of a commit-wide breakage, else None. An occurrence is part of one
    when its job failed, with the same signature, in >= `mass_failure_min_tests` distinct test methods (data sets
    folded) of >= 2 test classes (`_mass` = (methods, classes), set by RunContext.annotate). Only decides entries that
    would otherwise stay unknown, and never an entry with an owner, board or notes (a fixer may be working on it)."""
    n = rules.get("mass_failure_min_tests")
    n = 5 if n is None else n
    manual = manual or {}
    if not n or not free or any(manual.get(f) for f in ("owner", "board", "notes")):
        return None
    if all(o.get("_mass", (0, 0))[0] >= n and o["_mass"][1] >= 2 for o in free):
        low = min(o["_mass"][0] for o in free)
        return f"commit-wide breakage: >= {low} tests of >= 2 classes fail with the same error in the same job"
    return None


def classify(key, kind, occ, pr_identity="sha", rules=None, manual=None):
    """Decide flaky / real / unknown / infra for one `key#sig` entry. Same rules for every repository.

    flaky = fails, then passes on the same code. Evidence, strongest first:
      - a failure in a run that passed after a re-run (same commit): one is enough;
      - >= 2 failures outside a series, on different commits, >= `recurrence_min_hours` apart.
    A *series* (`o["_series"]` = its length, set by cmd_classify from allruns.jsonl) is the same key#sig failing
    in the same job on >= `series_min_runs` consecutive runs of a branch with no green run in between:
    a branch breakage, never flaky evidence. A failure within 24 h of a series of the same key#sig on another
    branch belongs to it (upmerge). A non-maintained branch (feature / PR branch, see
    `maintained_branches_regex`) counts as one commit, and a failure seen on one such branch only stays unknown.

    Optional repository rules (scan.json "parser"):
    - `same_commit_rule`: "any" = real when one commit fails in >= 3 jobs; "majority" = only when more
      than half of the failing commits do (a matrix-wide flake can hit 3 jobs of one commit by chance).
    - `single_job_real_commits` + `single_job_real_jobs` (regex on the job name, e.g. "lowest|dev"): real when
      every occurrence is in one matching job, on >= N commits (a lowest/dev-deps job that breaks on every run
      is a dependency break). Not for any job: a sharded suite runs each test in one job only.
    - `mass_failure_min_tests` (default 5, 0 = off): an entry that would end as unknown is real when every
      occurrence is in a job where that many test methods of >= 2 classes failed with the same signature
      (see mass_reason). `manual` = the entry's manual.json fields (owner/board/notes block that rule).
    `pr_identity` is kept for compatibility; every non-maintained branch now counts once."""
    rules = rules or {}
    text = " ".join([key] + [o["excerpt"] for o in occ])
    if kind == "unattributed":
        return "unknown", "failing test not visible in log (re-fetch full log)"
    if kind == "deprecation":
        return "real", "deprecation"
    if kind == "infra":
        return "infra", ("CI infrastructure (composer download), not a test" if key.startswith("INFRA composer")
                         else "CI infrastructure, not a test")
    if kind == "ci-error":  # `##[error]` annotation of a non-test step (static analysis, setup)
        hit = next((why for pat, why in FLAKY_PATTERNS if re.search(pat, text, re.I)), None)
        return ("flaky", hit) if hit else ("real", "CI step error (static analysis / setup), not a test")
    if kind == "retried":
        return "flaky", RETRIED_REASON
    if kind == "setup":
        return "real", "CI step fails outside the test runner (setup / toolchain)"
    for pat, why in REAL_PATTERNS:
        if re.search(pat, text, re.I):
            return "real", why
    if any(o.get("_rerun") for o in occ):
        return "flaky", "passed on re-run (same commit)"
    in_series = [o.get("_t", 0) for o in occ if o.get("_series")]
    # the same breakage reaches the other branches through upmerges: an isolated failure within 24 h of a
    # series of the same key#sig (any branch) belongs to that breakage
    free = [o for o in occ if not o.get("_series")
            and not any(abs(o.get("_t", 0) - t) <= 86400 for t in in_series)]
    if not free:
        return "real", f"branch breakage: fails in {max(o['_series'] for o in occ)} consecutive runs"
    maintained = re.compile(rules.get("maintained_branches_regex") or DEFAULT_MAINTAINED)
    ident = lambda o: o["sha"] if maintained.search(o.get("branch") or "") else ("branch", o.get("branch"))
    per_sha = {}
    for o in free:
        per_sha.setdefault(o["sha"], set()).add(o["job_id"])
    max_jobs_same_sha = max(len(v) for v in per_sha.values())
    if rules.get("same_commit_rule") == "majority":
        wide = sum(1 for v in per_sha.values() if len(v) >= 3)
        max_jobs_same_sha = max_jobs_same_sha if wide * 2 > len(per_sha) else min(max_jobs_same_sha, 2)
    if max_jobs_same_sha >= 3:
        return "real", f"fails in {max_jobs_same_sha} jobs of the same commit"
    n_single = rules.get("single_job_real_commits") or 0
    jobs = {o["job"] for o in free}
    if (n_single and len(jobs) == 1 and len(per_sha) >= n_single
            and re.search(rules.get("single_job_real_jobs") or r"(?!)", free[0]["job"])):
        return "real", f"fails in one job ({free[0]['job']}) on {len(per_sha)} commits: dependency/env break"
    free_text = " ".join([key] + [o["excerpt"] for o in free])
    for pat, why in FLAKY_PATTERNS:  # a timing / network signature is flaky evidence on any branch
        if re.search(pat, free_text, re.I):
            return "flaky", why
    mass = mass_reason(free, rules, manual)  # decides only what would otherwise stay unknown
    branches = {o.get("branch") for o in free}
    if len(branches) == 1 and not maintained.search(next(iter(branches)) or ""):
        return ("real", mass) if mass else ("unknown", "seen on one feature/PR branch only (likely caused by that branch)")
    ids = {ident(o) for o in free}
    if len(ids) >= 2:
        times = sorted(o.get("_t", 0) for o in free)
        hours = (times[-1] - times[0]) / 3600
        if hours >= (rules.get("recurrence_min_hours") or 48):
            return "flaky", f"fails intermittently on {len(ids)} unrelated commits over {int(hours // 24)} days"
        return ("real", mass) if mass else ("unknown", f"fails on {len(ids)} commits within {int(hours)} h (breakage or flake?)")
    return ("real", mass) if mass else ("unknown", "single occurrence, no flaky signature")


def migrate_legacy(old):
    """Old backlogs were keyed by test key only; split them into `key#sig` entries.
    Every signature split from a legacy entry inherits its manual fields."""
    out = {}
    for oid in sorted(old):
        e = old[oid]
        if e.get("id") == oid and "#" in oid:
            out[oid] = e
            continue
        bysig = {}
        for o in e.get("occurrences", []):
            bysig.setdefault(sig_of(e["kind"], o.get("excerpt", "")), []).append(o)
        if not bysig:
            bysig[sig_of(e["kind"], "")] = []
        for sg in sorted(bysig):
            nid = f"{e['key']}#{sg}"
            prev = out.get(nid)
            occ = bysig[sg] + (prev["occurrences"] if prev else [])
            out[nid] = {**e, "id": nid, "sig": sg, "occurrences": occ}
    return out


class Git:
    """`git merge-base --is-ancestor` with a cache; None when a commit is unknown to the clone."""
    def __init__(self, repo):
        self.repo, self.cache = repo, {}

    def is_ancestor(self, a, b):
        if (a, b) not in self.cache:
            r = subprocess.run(["git", "-C", self.repo, "merge-base", "--is-ancestor", a, b], capture_output=True)
            self.cache[(a, b)] = {0: True, 1: False}.get(r.returncode)
        return self.cache[(a, b)]


def fix_check(entry, git, prev_check):
    """Compare each occurrence with fixed_by.commits {branch: sha}.
    open_branches: occurrences on a branch below every fix branch (the fix never reaches it).
    regressed: occurrences whose commit already contains the fix (needs --repo; kept from the
    previous run otherwise, so `all` without --repo stays deterministic)."""
    commits = (entry.get("fixed_by") or {}).get("commits") or {}
    if not commits:
        return {}
    open_b, regressed = set(), set()
    for o in entry["occurrences"]:
        relevant = [c for b, c in sorted(commits.items()) if branch_version(b) <= branch_version(o.get("base") or o["branch"])]
        if not relevant:
            open_b.add(o.get("base") or o["branch"])
        elif git and all(git.is_ancestor(c, o["sha"]) for c in relevant):
            # contains every recorded fix commit: a regression (record a re-fix with --fix-commit to close it)
            regressed.add(o["run_id"])
    check = {"open_branches": sorted(open_b)}
    check["regressed_runs"] = sorted(regressed) if git else list(prev_check.get("regressed_runs", []))
    return check


def method_of(key):
    """Test method of a key, data set folded (`Class::m@set` -> `Class::m`); other keys are returned unchanged."""
    if "::" in key:
        c, m = key.split("::", 1)
        return f"{c}::{m.split('@', 1)[0]}"
    return key


def class_of(key):
    """Test class (PHPUnit) or spec file (`<package>/<file> › ...`) of a key; other keys are their own class."""
    return key.split("::", 1)[0] if "::" in key else key.split(" › ", 1)[0]


class RunContext:
    """Per-occurrence facts for classify(), computed on the fly (never stored):
    _rerun  - the run passed after a re-run (runs.jsonl conclusion "success");
    _series - length of the run of consecutive failures of this key#sig in this job on this branch
              (0 if shorter than `series_min_runs`), from allruns.jsonl (green runs included);
    _t      - run creation time (epoch seconds), for the recurrence gap."""

    def __init__(self, args, recs, scan):
        import datetime as dt
        self.min_runs = CFG.get("series_min_runs") or 3
        ledger = load_ledger(args)
        allruns = load_allruns(args)
        self.green_after_rerun = {rid for rid, r in ledger.items() if r.get("conclusion") == "success"}
        self.unsure_jobs = {}  # run_id -> job names stopped by a non-test failure (fatal, timeout, unattributed...)
        for r in recs:
            if r["kind"] != "test":
                self.unsure_jobs.setdefault(r["run_id"], set()).add(r["job"])
        self.created = {}
        for rid, r in allruns.items():
            self.created[rid] = r.get("created_at") or ""
        for rid in ledger:
            cached = jload(p(args, "cache", "runs", f"{rid}.json"), {}) or {}
            self.created.setdefault(rid, cached.get("created_at") or ((ledger[rid].get("date") or "") + "T00:00:00Z"))
        self.epoch = {}
        for rid, c in self.created.items():
            try:
                self.epoch[rid] = dt.datetime.strptime(c[:19], "%Y-%m-%dT%H:%M:%S").replace(
                    tzinfo=dt.timezone.utc).timestamp()
            except ValueError:
                self.epoch[rid] = 0
        # sequences of runs per (workflow, branch), oldest first; only pairs listed in allruns.jsonl
        seq = {}
        for rid, r in allruns.items():
            if r.get("conclusion") in ("success", "failure"):
                seq.setdefault((r["workflow"], r["branch"]), []).append(rid)
        for rid, r in ledger.items():  # failed runs fetched but missing from the listing
            if (r.get("workflow"), r.get("branch")) in seq and rid not in allruns:
                seq[(r["workflow"], r["branch"])].append(rid)
        self.seq = {k: sorted(set(v), key=lambda x: (self.created.get(x, ""), x)) for k, v in seq.items()}
        self.pos = {k: {rid: i for i, rid in enumerate(v)} for k, v in self.seq.items()}
        self.ledger, self.allruns, self._ok = ledger, allruns, {}
        self.missing = set()
        # commit-wide breakage: (job_id, sig) -> distinct test methods (data sets folded) and test classes
        meth, klass = {}, {}
        for r in recs:
            if r["kind"] in ("unattributed", "infra"):
                continue
            jk = (r["job_id"], r.get("sig") or sig_of(r["kind"], r.get("excerpt", "")))
            meth.setdefault(jk, set()).add(method_of(r["key"]))
            klass.setdefault(jk, set()).add(class_of(r["key"]))
        self.mass = {jk: (len(meth[jk]), len(klass[jk])) for jk in meth}

    def ok_prefix(self, pair, job):
        """prefix[i] = number of runs before i where the tests of `job` ran and the key surely passed: a green run
        (not a re-run), or a fetched failed run where `job` passed or failed on other tests only. A job stopped by a
        non-test failure, or a failed run whose logs were not fetched, is neutral."""
        key = (pair, job)
        if key not in self._ok:
            pre, n = [0], 0
            for rid in self.seq[pair]:
                concl = (self.allruns.get(rid) or self.ledger.get(rid) or {}).get("conclusion")
                passed = concl == "success" and rid not in self.green_after_rerun or (
                    rid in self.ledger and concl != "success" and job not in self.unsure_jobs.get(rid, set()))
                n += 1 if passed else 0
                pre.append(n)
            self._ok[key] = pre
        return self._ok[key]

    def annotate(self, occurrences, sig=None):
        out = [dict(o) for o in occurrences]
        groups = {}
        for o in out:
            o["_mass"] = self.mass.get((o["job_id"], sig), (0, 0))
            o["_rerun"] = o["run_id"] in self.green_after_rerun
            o["_t"] = self.epoch.get(o["run_id"], 0)
            o["_series"] = 0
            groups.setdefault(((o.get("workflow"), o.get("branch")), o.get("job")), []).append(o)
        for (pair, job), os_ in groups.items():
            if pair not in self.seq:
                self.missing.add(pair)
                continue
            pos, pre = self.pos[pair], self.ok_prefix(pair, job)
            os_ = sorted((o for o in os_ if o["run_id"] in pos), key=lambda o: pos[o["run_id"]])
            run = [os_[0]] if os_ else []
            for prev, cur in zip(os_, os_[1:]):
                if pre[pos[cur["run_id"]]] - pre[pos[prev["run_id"]] + 1] == 0 and cur["run_id"] != prev["run_id"]:
                    run.append(cur)
                    continue
                self._close(run)
                run = [cur]
            self._close(run)
        return out

    def _close(self, run):
        if len({o["run_id"] for o in run}) >= self.min_runs:
            for o in run:
                o["_series"] = len({x["run_id"] for x in run})


def manual_of(e):
    """The manual part of a backlog entry, as stored in manual.json: only fields that differ from their default."""
    m = {f: e[f] for f in MANUAL_KEYS if f in e and e[f] != MANUAL_KEY_DEFAULTS.get(f, "")}
    regressed = (e.get("fix_check") or {}).get("regressed_runs")
    if regressed:
        m["regressed_runs"] = regressed
    return m


def save_manual(args, backlog):
    """Write the manual fields of every backlog entry to manual.json (entries that only manual.json knows are kept)."""
    manual = jload(p(args, "manual.json"), {}) or {}
    for eid, e in backlog.items():
        m = manual_of(e)
        if m:
            manual[eid] = m
        else:
            manual.pop(eid, None)
    jdump(p(args, "manual.json"), manual)


def cmd_classify(args):
    """failures.jsonl + manual.json -> out/backlog.json (+ manual.json: regressed status). No previous backlog is read."""
    recs = [json.loads(l) for l in open(p(args, "failures.jsonl"), encoding="utf-8") if l.strip()]
    manual = jload(p(args, "manual.json"), {}) or {}
    git = Git(args.repo) if getattr(args, "repo", None) else None
    groups = {}
    for r in recs:
        sg = r.get("sig") or sig_of(r["kind"], r.get("excerpt", ""))
        groups.setdefault(f"{r['key']}#{sg}", []).append(r)
    scan = jload(p(args, "scan.json"), {}) or {}
    if scan.get("maintained_branches") and not CFG.get("maintained_branches_regex"):
        CFG["maintained_branches_regex"] = "^(" + "|".join(re.escape(b) for b in scan["maintained_branches"]) + ")$"
    ctx = RunContext(args, recs, scan)
    backlog = {}
    for eid in sorted(groups):
        occ = groups[eid]
        m = manual.get(eid, {})
        merged = {}
        for o in occ:
            merged[(o["run_id"], o["job_id"])] = {k: o[k] for k in
                ("run_id", "job_id", "job", "branch", "workflow", "event", "sha", "date", "excerpt", "base") if k in o}
        occurrences = [merged[k] for k in sorted(merged)]
        kind = occ[0]["kind"]
        key, sg = eid.rsplit("#", 1)
        cls, why = classify(key, kind, ctx.annotate(occurrences, sg), CFG.get("pr_commit_identity", "sha"), CFG, m)
        entry = {
            "id": eid, "key": key, "sig": sg, "kind": kind,
            "component": next((o["component"] for o in occ if o.get("component")), None),
            "classification": cls, "reason": why,
            "occurrences": occurrences,
            "links": m.get("links", []),
        }
        for f in MANUAL_FIELDS:
            entry[f] = m.get(f, MANUAL_DEFAULTS.get(f, ""))
        entry["fix_check"] = fix_check(entry, git, {"regressed_runs": m.get("regressed_runs", [])})
        if entry["fix_check"].get("regressed_runs"):
            entry["status"] = "regressed"
        backlog[eid] = entry
    orphans = sorted(set(manual) - set(backlog))
    if orphans:
        print(f"warning: {len(orphans)} manual.json ids have no failures.jsonl record (kept in manual.json): "
              f"{', '.join(orphans[:5])}", file=sys.stderr)
    save_manual(args, backlog)
    jdump(outp(args, "backlog.json"), backlog)
    write_stamp(args)
    c = {}
    for e in backlog.values():
        k = e.get("classification_override") or e.get("classification")
        c[k] = c.get(k, 0) + 1
    print(f"backlog: {len(backlog)} entries {dict(sorted(c.items()))}", file=sys.stderr)
    if ctx.missing:
        print(f"warning: no allruns.jsonl data for {len(ctx.missing)} workflow/branch pairs: series detection off "
              f"there (run `collect --all-runs`)", file=sys.stderr)


# ---------------------------------------------------------------- link (search)
def search_terms(entry):
    key = entry["key"]
    if "::" in key:
        cls, meth = key.split("::")
        return [meth, cls.rsplit("\\", 1)[-1]]
    if key.startswith("FATAL "):  # file name + first significant word of the message
        base = key.split(" ", 1)[1].rsplit("/", 1)[-1].replace(".php", "")
        word = next((w for w in re.findall(r"[A-Za-z]{4,}", entry["occurrences"][0]["excerpt"])
                     if w.lower() not in ("class", "fatal", "error", "cannot")), "")
        return [f"{base} {word}".strip()]
    if key.startswith("TIMEOUT "):  # component names are too generic; search CI timeouts on Windows
        return [f'"{key.split("/")[-1]}" timeout windows']
    return []  # UNATTRIBUTED: nothing to search until the full log is fetched


def cmd_link(args):
    ensure_out(args)
    backlog = jload(outp(args, "backlog.json"), {})
    todo = [k for k, e in sorted(backlog.items())
            if (e.get("classification_override") or e.get("classification")) in args.classes
            and (args.refresh or not e.get("links"))
            and (not args.match or re.search(args.match, k))]
    for key in todo:
        links = {}
        for term in search_terms(backlog[key])[:1 if args.quick else 2]:
            for kind in ("is:issue", "is:pull-request"):
                q = f"repo:{REPO} {kind} {term}"
                cache = p(args, "cache", "search", re.sub(r"[^\w.-]+", "_", q) + ".json")
                items = jload(cache)
                if items is None:
                    out = gh("-X", "GET", "search/issues", "-f", f"q={q}", "-f", "per_page=10",
                             "--jq", "[.items[] | {number, title, state, created_at, pr: (.pull_request != null)}]")
                    items = json.loads(out or "[]")
                    jdump(cache, items)
                    time.sleep(args.sleep)  # search API: ~10-30 req/min
                for it in items:
                    if re.match(r"Release v\d", it["title"]):  # release PRs list every change: noise
                        continue
                    links[it["number"]] = {"number": it["number"], "title": it["title"][:120],
                                           "state": it["state"], "pr": it["pr"], "date": it["created_at"][:10],
                                           "matched": term}
        backlog[key]["links"] = [links[n] for n in sorted(links, reverse=True)][:6]
        print(f"{key}: {len(links)} links", file=sys.stderr)
    jdump(outp(args, "backlog.json"), backlog)
    save_manual(args, backlog)
    write_stamp(args)


# ---------------------------------------------------------------- report
def md(s):
    return (s or "").replace("|", "\\|").replace("\n", " ")


def cmd_report(args):
    ensure_out(args)
    backlog = jload(outp(args, "backlog.json"), {})
    order = {"flaky": 0, "unknown": 1, "infra": 2, "real": 3}
    rows = sorted(backlog.values(), key=lambda e: (
        order.get(e.get("classification_override") or e["classification"], 9),
        -len(e["occurrences"]), e["id"]))
    meta = jload(p(args, "scan.json"), {}) or {}
    out = [f"# Flaky test backlog — {REPO}", "",
           f"Window: {meta.get('since', '?')} → {meta.get('until', '?')} · workflows: "
           f"{', '.join(meta.get('workflows', WORKFLOWS))} · events: {', '.join(meta.get('events', ['push']))}",
           "", "Generated by `flaky_scan.py report` from `out/backlog.json` (do not edit this file; set manual fields with `annotate`).",
           "", "| # | test / signature | sig | class | why | occ | branches | jobs | first excerpt | runs | links | status |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for i, e in enumerate(rows, 1):
        occ = e["occurrences"]
        cls = e.get("classification_override") or e["classification"]
        runs = sorted({o["run_id"] for o in occ})
        fb = e.get("fixed_by") or {}
        fixed = f" (fixed by #{fb['pr']})" if fb.get("pr") else ""
        if (e.get("fix_check") or {}).get("open_branches"):
            fixed += f" — open on {', '.join(e['fix_check']['open_branches'])}"
        out.append("| {} | `{}` | {} | **{}** | {} | {} | {} | {} | {} | {} | {} | {} |".format(
            i, md(e["key"]), e.get("sig", ""), cls, md(e["reason"]), len(occ),
            ", ".join(sorted({o["branch"] for o in occ})),
            md("; ".join(sorted({o["job"] for o in occ}))[:120]),
            md(occ[0]["excerpt"][:110] if occ else "(no occurrence left)"),
            " ".join(f"[{r}]({run_url(r)})" for r in runs[:4]) + (" …" if len(runs) > 4 else ""),
            " ".join(f"#{l['number']}{'(PR)' if l['pr'] else ''}" for l in e.get("links", [])[:4]) or "—",
            md(e.get("status", "new")) + md(fixed) + (f" — {md(e['notes'])}" if e.get("notes") else ""),
        ))
    with open(outp(args, "BACKLOG.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    print(f"wrote {outp(args, 'BACKLOG.md')} ({len(rows)} rows)", file=sys.stderr)


# ---------------------------------------------------------------- resolve (truncated logs)
GREP = re.compile(r"^\d+\) Symfony\\|KO src[\\/]|Remaining (direct|self|indirect).*deprecation|Unsilenced deprecation|"
                  r"Legacy deprecation|Other deprecation|Fatal error|Timeout src[\\/]|^(FAILURES|ERRORS)!|^\s*\d+x(: | in )")


def host_of(url):
    from urllib.parse import urlsplit
    return urlsplit(url).hostname or "?"


def scrub(text):
    """Replace any URL by its host so signed query strings are never printed or stored."""
    return re.sub(r"https?://[^\s\"']+", lambda m: host_of(m.group(0)), text)


def grep_lines(text, limit=40):
    lines = [clean(x) for x in text.splitlines()]
    out = []
    for i, l in enumerate(lines):
        if GREP.search(l):
            block = [l] + ([lines[i + 1].strip()] if re.match(r"^\s*\d+x", l) and i + 1 < len(lines) else [])
            for b in block:
                b = scrub(b)[:220]
                if b and b not in out:
                    out.append(b)
    return out[:limit]


def fetch_url(url, dest):
    r = subprocess.run(["curl", "-sS", "-L", "--max-time", "180", "-o", dest, "-w", "%{http_code}", url],
                       capture_output=True, text=True)
    return (r.stdout.strip() or "000"), scrub(r.stderr.strip())[:300]


EXTRACT_HIT = re.compile(r"^\d+\) [\w\\]+::|KO src[\\/]|Fatal error|PHP Fatal|Process completed with exit code")


def cmd_extract(args):
    """cache/logs -> cache/extract/<job>.txt: grep_lines() + `--context` lines after each failure header,
    capped at `--max-lines`. Agents read these, never the full logs."""
    n = 0
    for meta_path in sorted(glob.glob(p(args, "cache", "jobs", "*.json"))):
        job = jload(meta_path)
        src, dest = log_file(args, job["id"]), p(args, "cache", "extract", f"{job['id']}.txt")
        if not src or (os.path.exists(dest) and os.path.getmtime(dest) >= os.path.getmtime(src) and not args.refresh):
            continue
        lines = [scrub(clean(x)) for x in read_log(args, job["id"]).splitlines()]
        keep = set()
        for i, l in enumerate(lines):
            if EXTRACT_HIT.search(l):
                keep.update(range(i, min(len(lines), i + 1 + args.context)))
        body = [f"{i + 1}: {lines[i][:300]}" for i in sorted(keep)][:args.max_lines]
        head = [f"# job {job['id']} run {job['run_id']} {job.get('name', '')} ({len(lines)} lines)", "## grep",
                *grep_lines("\n".join(lines)), "## context"]
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "w", encoding="utf-8") as f:
            f.write("\n".join(head + body) + "\n")
        n += 1
    print(f"extract: {n} files written to cache/extract", file=sys.stderr)


def cmd_resolve(args):
    """UNATTRIBUTED jobs: stored tail -> check-run annotations -> full log -> none (--full-logs: full log always)."""
    recs = [json.loads(l) for l in open(p(args, "failures.jsonl"), encoding="utf-8") if l.strip()]
    meta_by_job = {r["job_id"]: r for r in recs}
    jobs = sorted({r["job_id"] for r in recs if r["kind"] == "unattributed"} | set(args.jobs or []))
    urls = jload(args.log_urls, {}) if args.log_urls else {}
    rows = []
    for jid in jobs:
        m = meta_by_job.get(jid, {})
        row = {"job_id": jid, "run_id": m.get("run_id"), "branch": m.get("branch", "?"),
               "workflow": m.get("workflow", "?"), "job": m.get("job", "?"),
               "source": "none", "lines": [], "log_host": None, "fetch": None}
        if row["branch"] in args.skip_branches:
            continue
        tail = read_log(args, jid)
        if any(re.match(r"^\d+\) Symfony\\|.*KO src|.*Fatal error", l) for l in grep_lines(tail)):
            row.update(source="tail", lines=grep_lines(tail))
        if row["source"] == "none" and not args.no_gh:
            try:
                ann = json.loads(gh(f"repos/{REPO}/check-runs/{jid}/annotations") or "[]")
                msgs = [scrub(f"{a.get('annotation_level')}: {a.get('message', '')}".replace("\n", " "))[:220] for a in ann]
                msgs = [x for x in msgs if not re.search(r"Process completed with exit code|Node\.js \d+", x)]
                if msgs:
                    row.update(source="annotations", lines=msgs)
            except RuntimeError as e:
                row["annotations_error"] = scrub(str(e))[:200]
        if row["source"] == "none" or (args.full_logs and row["source"] in ("tail", "annotations")):
            dest = p(args, "cache", "full", f"{jid}.log")
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            url, ok = urls.get(str(jid)), False
            if url:
                row["log_host"] = host_of(url)
                code, err = fetch_url(url, dest)
                row["fetch"] = f"HTTP {code}" + (f" - {err}" if err else "")
                ok = code == "200"
            elif not args.no_gh:
                try:
                    with open(dest, "w", encoding="utf-8") as f:
                        f.write(gh(f"repos/{REPO}/actions/jobs/{jid}/logs"))
                    row["fetch"], ok = "gh api ok", True
                except RuntimeError as e:
                    row["fetch"] = scrub(str(e))[:300]
            else:
                row["fetch"] = "no URL and --no-gh"
            if ok and os.path.getsize(dest) > 0:
                text = open(dest, encoding="utf-8", errors="replace").read()
                row.update(source="full log", lines=grep_lines(text))
                save_job(args, row["run_id"] or 0, jid, m.get("job", ""), text)  # longest log wins; `all` re-attributes
                os.remove(dest)  # kept gzipped in cache/logs
            elif os.path.exists(dest):
                os.remove(dest)
        if row["source"] == "none":
            row["lines"] = grep_lines(tail)[:3] or ["unattributed (log truncated)"]
        rows.append(row)
    jdump(p(args, "resolve.json"), rows)
    out = ["# Unattributed jobs - resolution attempts", "",
           "Order: stored tail -> check-run annotations -> full log (signed URL / gh) -> none. Signed query strings are never stored.", "",
           "| job | branch | job name | run | source | log host | fetch | extracted lines |", "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        out.append("| {} | {} | {} | [{}]({}) | **{}** | {} | {} | {} |".format(
            r["job_id"], r["branch"], md(r["job"]), r["run_id"], run_url(r["run_id"]), r["source"],
            r["log_host"] or "-", md(r["fetch"] or "-"), md("<br>".join(r["lines"][:10]))))
    with open(p(args, "RESOLVE.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    by = {}
    for r in rows:
        by[r["source"]] = by.get(r["source"], 0) + 1
    print(f"resolve: {len(rows)} jobs {dict(sorted(by.items()))}; wrote RESOLVE.md (run `all` next)", file=sys.stderr)


def cmd_annotate(args):
    ensure_out(args)
    backlog = jload(outp(args, "backlog.json"), {})
    hits = [k for k in sorted(backlog) if re.search(args.match, k)]
    if len(hits) > 1 and args.all_sigs:
        for h in hits:
            sub_args = argparse.Namespace(**{**vars(args), "match": "^" + re.escape(h) + "$", "all_sigs": False})
            cmd_annotate(sub_args)
        return
    if len(hits) != 1:
        sys.exit(f"--match must select exactly one entry, got {len(hits)}: {hits[:5]}")
    e = backlog[hits[0]]
    if args.status:
        e["status"] = args.status
    if args.owner is not None:
        e["owner"] = args.owner
    if args.override is not None:
        e["classification_override"] = args.override
    if args.notes is not None:
        e["notes"] = args.notes
    if args.append_notes:
        import datetime as dt
        line = f"{dt.datetime.now(dt.timezone.utc).date().isoformat()}: {args.append_notes}"
        e["notes"] = f"{e['notes']}\n{line}" if e.get("notes") else line
    if args.board is not None:
        e["board"] = args.board
    if args.fixed_by is not None or args.fix_commit:
        fb = dict(e.get("fixed_by") or {})
        if args.fixed_by is not None:
            fb["pr"] = int(args.fixed_by)
        if args.merged_at:
            fb["merged_at"] = args.merged_at
        commits = dict(fb.get("commits") or {})
        for spec in args.fix_commit or []:
            b, _, sha = spec.partition("=")
            commits[b] = sha[:11]
        fb["commits"] = commits
        e["fixed_by"] = fb
    jdump(outp(args, "backlog.json"), backlog)
    save_manual(args, backlog)
    write_stamp(args)
    print(f"{hits[0]}: status={e['status']} override={e['classification_override'] or '-'}"
          f"{' fixed_by=#' + str(e['fixed_by']['pr']) if (e.get('fixed_by') or {}).get('pr') else ''}", file=sys.stderr)


# ---------------------------------------------------------------- seen / backfill
def entry_line(e):
    occ = e["occurrences"]
    dates = sorted(o["date"] for o in occ) or ["?"]
    fb = e.get("fixed_by") or {}
    fix = f" fixed_by=#{fb['pr']}" if fb.get("pr") else ""
    opn = (e.get("fix_check") or {}).get("open_branches")
    return (f"{e['id']} | {e.get('classification_override') or e['classification']} | {e.get('status', 'new')}{fix}"
            f"{' open_on=' + ','.join(opn) if opn else ''} | first {dates[0]} | last {dates[-1]} | {len(occ)} occ")


def cmd_seen(args):
    """Answer: run already classified? / error already seen? / already fixed?"""
    ensure_out(args)
    backlog = jload(outp(args, "backlog.json"), {}) or {}
    ledger = load_ledger(args)
    if args.run:
        r = ledger.get(args.run)
        print(f"run {args.run}: " + (f"in runs.jsonl ({r['branch']} {r['sha']} {r['date']}, "
                                      f"{len(r['parsed_job_ids'])} parsed / {len(r['unattributed_job_ids'])} unattributed jobs)"
                                      if r else "NOT in runs.jsonl (not processed yet)"))
    hits = []
    for eid in sorted(backlog):
        e = backlog[eid]
        if args.key and not re.search(args.key, e["key"]):
            continue
        if args.run and not any(o["run_id"] == args.run for o in e["occurrences"]):
            continue
        if args.job and not any(o["job_id"] == args.job for o in e["occurrences"]):
            continue
        if args.excerpt is not None and (e["kind"] in CONSTANT_SIG_KINDS or e.get("sig") != sig_of(e["kind"], args.excerpt)):
            continue
        hits.append(e)
    if args.excerpt is not None and not hits:
        print(f"signature {sig_of('test', args.excerpt)}: never seen")
    for e in hits:
        print(entry_line(e))
    if not (args.run or args.job or args.excerpt is not None or args.key):
        sys.exit("give --run, --job, --excerpt and/or --key")


FIX_NOTE = re.compile(r"(?:[Ff]ixed (?:in CI )?by|merged on \S+ by) #(\d+)")


def cmd_backfill(args):
    """Fill fixed_by {pr, merged_at, commits{branch: sha}} from "fixed by #NNNN" notes, using the
    merge commit found with `git log --first-parent --grep` on the lowest branch of an upstream clone."""
    ensure_out(args)
    backlog = jload(outp(args, "backlog.json"), {}) or {}
    branches = sorted({o["branch"] for e in backlog.values() for o in e["occurrences"]} | set(args.branches),
                      key=lambda b: (branch_version(b), b))
    found = {}
    for eid in sorted(backlog):
        e = backlog[eid]
        if (e.get("fixed_by") or {}).get("commits") and not args.refresh:
            continue
        m = FIX_NOTE.search(e.get("notes") or "")
        if not m:
            continue
        pr = int(m.group(1))
        if pr not in found:
            found[pr] = None
            for b in branches:
                r = subprocess.run(["git", "-C", args.repo, "log", f"{args.remote}/{b}", "--first-parent", "-E",
                                    f"--grep=#{pr}([^0-9]|$)", "--format=%H %cI"], capture_output=True, text=True)
                lines = [l for l in r.stdout.splitlines() if l.strip()]
                if r.returncode == 0 and lines:
                    sha, date = lines[-1].split()
                    found[pr] = (b, sha[:11], date)
                    break
        if not found[pr]:
            print(f"{eid}: #{pr} not found in {args.repo}", file=sys.stderr)
            continue
        b, sha, date = found[pr]
        e["fixed_by"] = {"pr": pr, "merged_at": date, "commits": {b: sha}}
        print(f"{eid}: fixed_by #{pr} {b}={sha}", file=sys.stderr)
    jdump(outp(args, "backlog.json"), backlog)
    save_manual(args, backlog)
    write_stamp(args)


# ---------------------------------------------------------------- candidates
def kb_patterns(path):
    """Rows of KNOWLEDGE.md section 6: (first cell, second cell, third cell, literal fragments to look for, line)."""
    if not os.path.exists(path):
        return []
    text = open(path, encoding="utf-8").read()
    m = re.search(r"^## 6\. .*?$(.*?)(?=^## )", text, re.M | re.S)
    rows = []
    first = text[:m.start(1)].count("\n") + 1 if m else 0
    for n, line in enumerate(m.group(1).splitlines() if m else [], first):
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 3 or cells[0] in ("Signature", "") or set(cells[0]) <= set("-"):
            continue
        frags = []
        for f_ in re.findall(r"`([^`]+)`", cells[0]):
            f_ = re.split(r"[\"(]", f_)[0].strip()
            if len(f_) >= 10:
                frags.append(f_)
        rows.append((cells[0], cells[1], cells[2], frags, n))
    return rows


def repro_notes(repro_dir):
    """[(path relative to the KB root, text)] of every repro/<slug>/README.md (long investigation notes)."""
    out_ = []
    for path in sorted(glob.glob(os.path.join(repro_dir, "*", "README.md"))):
        with open(path, encoding="utf-8") as f:
            out_.append((os.path.relpath(path, os.path.dirname(repro_dir)).replace(os.sep, "/"), f.read()))
    return out_


def short_component(e):
    comp = e.get("component") or ""
    if CFG.get("component_regex"):
        m = re.search(CFG["component_regex"], e["key"])
        if m:
            return m.group(1)
    m = re.search(r"src/Symfony/(?:Component|Bridge|Bundle|Contracts)/([\w/]+)", comp)
    if m:
        return m.group(1).replace("/", "-")
    m = re.match(r"Symfony\\(?:Component|Bridge|Bundle|Contracts)\\(\w+)", e["key"])
    if m:
        return m.group(1)
    m = re.match(r"Symfony\\UX\\(\w+)", e["key"]) or re.match(r"src/(\w+)/", e["key"])  # symfony/ux packages
    return m.group(1) if m else re.sub(r"\W+", "-", e["key"].split(" ")[0]).strip("-") or "misc"


def test_path(key):
    if " › " in key:  # JS test (Playwright / Vitest): "<file> › <title>"
        return key.split(" › ")[0]
    if "::" not in key:
        return None
    cls = key.split("::")[0]
    for prefix, directory in CFG.get("test_paths", []):
        if cls.startswith(prefix):
            return directory + cls[len(prefix):].replace("\\", "/") + ".php"
    m = re.match(r"Symfony\\UX\\(\w+)\\(?:(.+?)\\)?Tests\\(.+)::", key)  # symfony/ux: src/<Pkg>[/src/<sub>]/tests/...
    if m:
        sub = f"src/{m.group(2).replace(chr(92), '/')}/" if m.group(2) else ""
        return f"src/{m.group(1)}/{sub}tests/{m.group(3).replace(chr(92), '/')}.php"
    return "src/" + cls.replace("\\", "/") + ".php"


def candidate_scopes(e, out_of_scope=()):
    """(scope suffix, occurrences) pairs that make this entry a candidate.
    Occurrences on out-of-scope branches (scan.json out_of_scope_branches) never count."""
    cls = e.get("classification_override") or e["classification"]
    if cls not in ("flaky", "unknown") or e["kind"] in ("infra", "unattributed", "setup"):
        return []
    occ = [o for o in e["occurrences"] if (o.get("base") or o["branch"]) not in out_of_scope]
    if not occ:
        return []
    if e.get("status", "new") in OPEN_STATUSES:
        return [("", occ)]
    opn = [b for b in (e.get("fix_check") or {}).get("open_branches") or [] if b not in out_of_scope]
    if opn:
        return [("--open-" + "-".join(opn), [o for o in occ if (o.get("base") or o["branch"]) in opn])]
    return []


def waiting_for_repeat(backlog, out_of_scope, kb, days, until):
    """Entry ids left out of the ranked candidates table (scan.json stale_single_days; 0 or no `until` = off):
    exactly one in-scope, dated occurrence older than `days` before `until`; no KNOWLEDGE.md section 6 match;
    no sibling (another entry with the same key, any sig; or with the same sig that is fixed / fix-proposed
    or has >= 2 occurrences); status new with no owner, board, notes or classification override.
    Nothing is closed: a second occurrence brings the entry back."""
    if not days or not until:
        return set()
    import datetime
    cutoff = (datetime.date.fromisoformat(until[:10]) - datetime.timedelta(days=days)).isoformat()
    by_key, by_sig = {}, {}
    for eid, e in backlog.items():
        by_key.setdefault(e["key"], []).append(eid)
        by_sig.setdefault(e["sig"], []).append(eid)
    hidden = set()
    for eid, e in backlog.items():
        scopes = candidate_scopes(e, out_of_scope)
        if len(scopes) != 1 or scopes[0][0] or len(scopes[0][1]) != 1:
            continue
        o = scopes[0][1][0]
        if not o.get("date") or o["date"][:10] >= cutoff:
            continue
        if e.get("status", "new") != "new" or any(e.get(k) for k in ("owner", "board", "notes", "classification_override")):
            continue
        text = " ".join([e["key"], o.get("excerpt", "")])
        if any(any(f_ in text for f_ in r[3]) for r in kb):
            continue
        if len(by_key[e["key"]]) > 1:
            continue
        if any(x != eid and (backlog[x].get("status") in ("fixed", "fix-proposed") or len(backlog[x]["occurrences"]) >= 2)
               for x in by_sig[e["sig"]]):
            continue
        hidden.add(eid)
    return hidden


def default_kb():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "KNOWLEDGE.md")


def candidate_fnames(items):
    """(entry id, scope) -> candidate file name. Base name `<component>--<method>--<sig><scope>.md`; only names
    shared by several entries (same method and signature in sibling test classes, e.g. the Php/Xml/Yaml
    FrameworkExtensionTest variants) get the test class, then a hash of the entry id if still shared.
    Also returns the (entry id, scope) pairs whose name was shared (their annotate hint needs the class)."""
    import hashlib

    def clean(x):
        x = re.sub(r"[^\w.\-]+", "-", x)
        if len(x) > 150:  # file name limit (255 bytes): long test names keep a prefix + a hash of the whole name
            x = x[:120] + "-" + hashlib.sha1(x.encode()).hexdigest()[:8]
        return x + ".md"
    base = {(eid, scope): clean(f"{short_component(e)}--{meth}--{e['sig']}{scope}") for eid, e, scope, occ, meth in items}
    count = {}
    for n in base.values():
        count[n] = count.get(n, 0) + 1
    out, shared = {}, set()
    for eid, e, scope, occ, meth in items:
        n = base[(eid, scope)]
        if count[n] > 1:
            shared.add((eid, scope))
        if count[n] > 1 and "::" in e["key"]:
            cls = e["key"].split("::")[0].split("\\")[-1]
            n = clean(f"{short_component(e)}--{cls}--{meth}--{e['sig']}{scope}")
        out[(eid, scope)] = n
    count = {}
    for n in out.values():
        count[n] = count.get(n, 0) + 1
    for k, n in out.items():
        if count[n] > 1:
            out[k] = n[:-3] + "--" + hashlib.sha1(k[0].encode()).hexdigest()[:6] + ".md"
    return out, shared


def single_branch_noise(items, green_after_rerun, min_branches, maintained=None):
    """(entry id, scope) pairs not written as candidates (scan.json candidate_min_branches; 0 = off): the test class
    + signature group (the entry alone for a key without `::`) failed on fewer than `min_branches` distinct branches
    (for PR runs, `<owner>:<head branch>`), never on a maintained branch (`maintained`, a compiled regex), and never
    in a run that passed on re-run, and the entry is not annotated (status new, no owner, board, notes or override).
    These are the bugs of the feature / PR branch."""
    if not min_branches:
        return set()
    def group(eid, e):
        return (e["key"].split("::")[0], e["sig"]) if "::" in e["key"] else (eid,)
    branches, rerun = {}, set()
    for eid, e, scope, occ, meth in items:
        g = group(eid, e)
        branches.setdefault(g, set()).update(o["branch"] for o in occ)
        if any(o["run_id"] in green_after_rerun or maintained and maintained.search(o["branch"] or "") for o in occ):
            rerun.add(g)  # a re-run pass or a maintained branch keeps the group
    return {(eid, scope) for eid, e, scope, occ, meth in items
            if len(branches[group(eid, e)]) < min_branches and group(eid, e) not in rerun
            and e.get("status", "new") == "new"
            and not any(e.get(k) for k in ("owner", "board", "notes", "classification_override"))}


def cmd_candidates(args):
    ensure_out(args)
    backlog = jload(outp(args, "backlog.json"), {}) or {}
    kb_path = os.path.abspath(args.kb or default_kb())
    kb = kb_patterns(kb_path)
    notes = repro_notes(os.path.join(os.path.dirname(kb_path), "repro"))
    scan = jload(p(args, "scan.json"), {}) or {}
    out_of_scope = tuple(scan.get("out_of_scope_branches", []))
    days = int(scan.get("stale_single_days") or 0)
    waiting = waiting_for_repeat(backlog, out_of_scope, kb, days, scan.get("until") or "")
    outdir = outp(args, "candidates")
    os.makedirs(outdir, exist_ok=True)
    written, index = set(), []
    items = []
    for eid in sorted(backlog):
        e = backlog[eid]
        for scope, occ in candidate_scopes(e, out_of_scope):
            meth = (e["key"].split("::")[-1] if "::" in e["key"]
                    else re.sub(r"\W+", "-", e["key"].split(" › ", 1)[1]).strip("-")[-90:].strip("-") if " › " in e["key"]
                    else re.sub(r"\W+", "-", e["key"]).strip("-"))
            items.append((eid, e, scope, occ, meth))
    min_br = int(scan.get("candidate_min_branches") or 0)
    maintained = re.compile(CFG.get("maintained_branches_regex") or (
        "^(" + "|".join(re.escape(b) for b in scan["maintained_branches"]) + ")$" if scan.get("maintained_branches")
        else DEFAULT_MAINTAINED))
    noise = single_branch_noise(items, {rid for rid, r in load_ledger(args).items() if r.get("conclusion") == "success"},
                                min_br, maintained)
    items = [x for x in items if (x[0], x[2]) not in noise]
    fnames, shared = candidate_fnames(items)
    for eid, e, scope, occ, meth in items:
        fname = fnames[(eid, scope)]
        written.add(fname)
        cls = e.get("classification_override") or e["classification"]
        fb = e.get("fixed_by") or {}
        branches = sorted({o["branch"] for o in occ}, key=lambda b: (branch_version(b), b))
        text = " ".join([e["key"]] + [o["excerpt"] for o in occ])
        kb_hits = [r for r in kb if any(f_ in text for f_ in r[3])]
        windows_only = all("windows" in o["workflow"] for o in occ)
        tp = test_path(e["key"])
        lines = [
            f"# {e['key']}", "",
            "<!-- generated by flaky_scan.py candidates; do not edit: set manual fields with `annotate` (manual.json) -->", "",
            "| field | value |", "|---|---|",
            f"| test | `{md(e['key'])}` |",
            f"| signature | `{e['sig']}` (entry id `{md(eid)}`) |",
            f"| class | {cls} ({md(e['reason'])}) |",
            f"| status | {e.get('status', 'new')}{' (scope: branches ' + ', '.join(branches) + ' not reached by the fix)' if scope else ''} |",
            f"| owner | {md(e.get('owner')) or '—'} |",
            f"| board record | {md(e.get('board')) or '— (not picked)'} |",
            f"| branches | {', '.join(branches)} |",
            f"| first / last seen | {min(o['date'] for o in occ)} / {max(o['date'] for o in occ)} |", "",
            "## Occurrences", "",
            "| run | job | branch | job name | sha | date | excerpt |", "|---|---|---|---|---|---|---|"]
        for o in sorted(occ, key=lambda o: (o["date"], o["run_id"], o["job_id"])):
            lines.append(f"| [{o['run_id']}]({run_url(o['run_id'])}) | [{o['job_id']}]({job_url(o['run_id'], o['job_id'])}) "
                         f"| {o['branch']} | {md(o['job'])} | {o['sha']} | {o['date']} | {md(o['excerpt'][:160])} |")
        lines += ["", "## Notes, links and fix status", ""]
        lines.append(f"- Notes: {md(e.get('notes')) or '—'}")
        lines.append("- Related issues/PRs (full-text search, may be noise): " +
                     (", ".join(f"#{l['number']}{' (PR)' if l['pr'] else ''} {md(l['title'][:60])}" for l in e.get("links", [])) or "—"))
        if fb.get("pr"):
            lines.append(f"- Fixed by #{fb['pr']} (merged {fb.get('merged_at', '?')}; commits "
                         f"{', '.join(f'{b}={c}' for b, c in sorted((fb.get('commits') or {}).items()))}).")
        chk = e.get("fix_check") or {}
        if chk.get("open_branches"):
            lines.append(f"- The fix does not reach: {', '.join(chk['open_branches'])} (lower than every fix commit).")
        if chk.get("regressed_runs"):
            lines.append(f"- REGRESSED after the fix in runs {', '.join(map(str, chk['regressed_runs']))}.")
        if not fb.get("pr"):
            lines.append("- No upstream fix recorded.")
        kb_rel = os.path.relpath(kb_path, outdir).replace(os.sep, "/")
        lines.append("- KNOWLEDGE.md section 6 pattern: " + (
            "; ".join(f"[line {r[4]}]({kb_rel}) (`{md(r[3][0][:60]) if r[3] else '?'}`)" for r in kb_hits)
            if kb_hits else "none matched"))
        cls_short = e["key"].split("::")[0].split("\\")[-1] if "::" in e["key"] else None
        note_hits = [n_ for n_, text_ in notes if (cls_short and f"{cls_short}::{meth}" in text_) or (e.get("board") and re.search(
            r"\b" + re.escape(e["board"].replace("fix-", "")) + r"\b", text_.split("\n", 1)[0]))]
        lines.append("- Investigation notes: " + (", ".join(
            f"[{n_}]({os.path.relpath(os.path.join(os.path.dirname(kb_path), n_), outdir).replace(os.sep, '/')})"
            for n_ in note_hits) if note_hits else "none (write one from `repro/TEMPLATE.md` when you investigate)"))
        lines += ["", "## Worker brief", "",
                  f"- Base branch to try: **{branches[0]}** (lowest branch with an occurrence); first check lower maintained "
                  f"branches with `git show upstream/<branch>:{tp or '<test file>'}` (KNOWLEDGE.md section 1 step 3).",
                  f"- Test: `{tp}`" if tp else f"- Signature `{md(e['key'])}` is not a single test: find the failing test in the run logs first.",
                  "- Duplicates: search merged PRs and issues by method name (KNOWLEDGE.md section 1 step 2).",
                  "- Repro: " + ("Windows only: KNOWLEDGE.md section 2b (fork Actions repro). " if windows_only else "")
                  + "Inject the delay at the suspected point rather than looping (KNOWLEDGE.md section 6b).",
                  "- Done when: the fix branch is pushed (or the entry is rejected), `flaky_scan.py annotate "
                  f"'{(re.escape(e['key'].split('::')[0].split(chr(92))[-1] + '::') if (eid, scope) in shared else '') + meth + '#' + e['sig'] if '::' in e['key'] else re.escape(eid)}' --status fix-proposed|wontfix --owner <you> --notes ... [--board fix-NN]` is committed, "
                  "and the board record is updated."]
        with open(os.path.join(outdir, fname), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        index.append((fname, e, cls, branches, occ, eid in waiting and not scope))
    for old in sorted(glob.glob(os.path.join(outdir, "*.md"))):
        if os.path.basename(old) not in written and os.path.basename(old) != "README.md":
            os.remove(old)
    out = ["# Flaky candidates", "",
           "Generated by `flaky_scan.py candidates` (part of `all`): one file per open flaky/unknown entry "
           "(status new, triaged or regressed, or a branch a fix does not reach). Do not edit; use `annotate`."
           + (f" Out-of-scope branches (scan.json): {', '.join(out_of_scope)}." if out_of_scope else "")
           + (f" Not listed, no file: {len(noise)} entries whose test class + signature failed on fewer than {min_br} "
              "branches and never in a run that passed on re-run (scan.json `candidate_min_branches`; on PR runs, "
              "the PR's own bugs). See ../BACKLOG.md for them." if noise else ""), "",
           "| file | test | sig | class | status | branches | occ | last seen | board |", "|---|---|---|---|---|---|---|---|---|"]
    def row(fname, e, cls, branches, occ, _):
        return (f"| [{fname}]({fname}) | `{md(e['key'].split(chr(92))[-1])}` | {e['sig']} | {cls} | {e.get('status', 'new')} "
                f"| {', '.join(branches)} | {len(occ)} | {max(o['date'] for o in occ)} | {md(e.get('board')) or '—'} |")
    ranked = sorted(index, key=lambda x: (-len(x[4]), x[0]))
    out += [row(*x) for x in ranked if not x[5]]
    rest = [x for x in ranked if x[5]]
    if rest:
        out += ["", "## Waiting for a repeat", "",
                f"{len(rest)} entries with one occurrence older than {days} days before the scan end ({scan['until'][:10]}), "
                "no KNOWLEDGE.md section 6 match, no sibling entry (same test, or same signature fixed or seen twice) "
                "and not annotated (scan.json `stale_single_days`; KNOWLEDGE.md section 1 gate). Not fixer targets: "
                "a second occurrence puts them back in the table above. Their files are still generated."
                + (f" {scan['stale_single_note']}" if scan.get("stale_single_note") else ""), "",
                "<details><summary>List</summary>", "",
                "| file | test | sig | class | status | branches | occ | last seen | board |", "|---|---|---|---|---|---|---|---|---|"]
        out += [row(*x) for x in sorted(rest, key=lambda x: (max(o["date"] for o in x[4]), x[0]), reverse=True)]
        out += ["", "</details>"]
    with open(os.path.join(outdir, "README.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    print(f"candidates: {len(index)} files in {outdir}, {len(rest)} waiting for a repeat, {len(noise)} not listed (single branch)",
          file=sys.stderr)


def cmd_pipe(args):
    """out/backlog.json -> stdout JSON: the board's pipe counts for this state dir (the repo's Fixes column).
    Counted among the entries `candidates` lists (same scopes, single-branch noise and waiting-for-repeat filters),
    with no board record: to_classify = class unknown and status new; candidates = class flaky, status new or regressed."""
    ensure_out(args)
    backlog = jload(outp(args, "backlog.json"), {}) or {}
    scan = jload(p(args, "scan.json"), {}) or {}
    out_of_scope = tuple(scan.get("out_of_scope_branches", []))
    kb = kb_patterns(os.path.abspath(args.kb or default_kb()))
    waiting = waiting_for_repeat(backlog, out_of_scope, kb, int(scan.get("stale_single_days") or 0), scan.get("until") or "")
    items = [(eid, e, scope, occ, None) for eid, e in sorted(backlog.items()) for scope, occ in candidate_scopes(e, out_of_scope)]
    maintained = re.compile(CFG.get("maintained_branches_regex") or (
        "^(" + "|".join(re.escape(b) for b in scan["maintained_branches"]) + ")$" if scan.get("maintained_branches")
        else DEFAULT_MAINTAINED))
    noise = single_branch_noise(items, {rid for rid, r in load_ledger(args).items() if r.get("conclusion") == "success"},
                                int(scan.get("candidate_min_branches") or 0), maintained)
    listed = {eid for eid, e, scope, occ, _ in items if (eid, scope) not in noise and not (eid in waiting and not scope)}
    n = {"to_classify": 0, "candidates": 0}
    for eid in listed:
        e = backlog[eid]
        cls, status = e.get("classification_override") or e["classification"], e.get("status", "new")
        if e.get("board"):
            continue
        if cls == "unknown" and status == "new":
            n["to_classify"] += 1
        elif cls == "flaky" and status in ("new", "regressed"):
            n["candidates"] += 1
    print(json.dumps({**n, "until": scan.get("until") or ""}, sort_keys=True))


def cmd_all(args):
    cmd_parse(args)
    cmd_classify(args)
    cmd_report(args)
    cmd_candidates(args)


# ---------------------------------------------------------------- rebuild-check
REBUILD_INPUTS = ("failures.jsonl", "runs.jsonl", "allruns.jsonl", "scan.json", "manual.json")


def rebuild_diff(src):
    """Rebuild backlog.json of state directory `src` from its inputs only, in an empty temp dir: parse (no cache)
    + classify, no --repo. Return the ids that differ from src/out/backlog.json, plus
    "manual.json: <id>" for each manual.json id with no failures.jsonl record."""
    import shutil
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        for name in REBUILD_INPUTS:
            if os.path.exists(os.path.join(src, name)):
                shutil.copy(os.path.join(src, name), tmp)
        ns = argparse.Namespace(dir=tmp, repo=None)
        cmd_parse(ns)
        cmd_classify(ns)
        new = jload(os.path.join(tmp, "out", "backlog.json"), {}) or {}
    old = jload(os.path.join(src, "out", "backlog.json"), {}) or {}
    manual = jload(os.path.join(src, "manual.json"), {}) or {}

    def dump(e):
        return json.dumps(e, indent=1, sort_keys=True, ensure_ascii=False)
    return (sorted(i for i in set(old) | set(new) if dump(old.get(i)) != dump(new.get(i)))
            + [f"manual.json: {i}" for i in sorted(set(manual) - set(new))])


def cmd_rebuild_check(args):
    """Is out/backlog.json what failures/runs/allruns.jsonl + scan.json + manual.json alone give? Prints differing ids."""
    missing = [n for n in ("scan.json", "failures.jsonl", "manual.json") if not os.path.exists(p(args, n))]
    if missing:
        raise SystemExit(f"rebuild-check {args.dir}: missing {', '.join(missing)}")
    ensure_out(args)
    ids = rebuild_diff(os.path.abspath(args.dir))
    for i in ids:
        print(i)
    print(f"rebuild-check {args.dir}: {'identical' if not ids else f'{len(ids)} entries differ'}", file=sys.stderr)
    if ids:
        raise SystemExit(1)


# ---------------------------------------------------------------- selftest
def cmd_selftest(args):
    """Parse selftest/<case>.log with the "parser" block of the state directory named in selftest/cases.json
    ("." = symfony/symfony) and compare with selftest/<case>.expected.json (--update rewrites them)."""
    here = os.path.dirname(os.path.abspath(__file__))
    base = os.path.join(here, "selftest")
    cases = jload(os.path.join(base, "cases.json"), {}) or {}
    failed = []
    for name in sorted(cases):
        scan = jload(os.path.join(here, cases[name], "scan.json"), {}) or {}
        apply_parser_config(scan.get("parser") or {})
        with open(os.path.join(base, f"{name}.log"), encoding="utf-8") as f:
            got = parse_log(f.read())[0]
        exp_path = os.path.join(base, f"{name}.expected.json")
        if args.update:
            jdump(exp_path, got)
        elif got != jload(exp_path):
            failed.append(name)
            print(f"FAIL {name}:\n  expected {json.dumps(jload(exp_path), ensure_ascii=False)}\n  got      "
                  f"{json.dumps(got, ensure_ascii=False)}", file=sys.stderr)
    apply_parser_config({})
    # waiting_for_repeat (scan.json stale_single_days): synthetic backlog, until 2026-11-30, 30 days
    def ent(key, sig, *dates, **kw):
        occ = [{"branch": "8.2", "date": d, "excerpt": kw.pop("excerpt", "boom"), "workflow": "unit-tests.yml"} for d in dates]
        return {"key": key, "sig": sig, "classification": "flaky", "kind": "test", "occurrences": occ, **kw}
    bl = {"old": ent("A::t", "s1", "2026-10-01"), "recent": ent("B::t", "s2", "2026-11-15"),
          "nodate": ent("C::t", "s3", ""), "twice": ent("D::t", "s4", "2026-10-01", "2026-10-02"),
          "kb": ent("E::t", "s5", "2026-10-01", excerpt="Idle timeout reached for x"),
          "key1": ent("F::t", "s6", "2026-10-01"), "key2": ent("F::t", "s7", "2026-10-01"),
          "sig1": ent("G::t", "s8", "2026-10-01"), "sig2": ent("H::t", "s8", "2026-10-01", "2026-10-03"),
          "noted": ent("I::t", "s9", "2026-10-01", notes="watch"), "triaged": ent("J::t", "s10", "2026-10-01", status="triaged"),
          "real": dict(ent("K::t", "s11", "2026-10-01"), classification="real")}
    kb_rows = [("x", "", "", ["Idle timeout reached"])]
    got = sorted(waiting_for_repeat(bl, (), kb_rows, 30, "2026-11-30"))
    off = sorted(waiting_for_repeat(bl, (), kb_rows, 0, "2026-11-30"))
    cases = dict(cases, waiting_for_repeat=None)
    if got != ["old"] or off:
        failed.append("waiting_for_repeat")
        print(f"FAIL waiting_for_repeat: expected ['old'] and [] (off), got {got} and {off}", file=sys.stderr)
    # mass_failure_min_tests: commit-wide breakage decides only would-be-unknown entries
    def mo(sha, job, mass, t=0):
        return {"run_id": job, "job_id": job, "job": "Unit", "branch": "8.2", "sha": sha, "excerpt": "boom",
                "_mass": mass, "_t": t, "_series": 0, "_rerun": False}
    mass_cases = {
        "mass": (classify("A::t", "test", [mo("s1", 1, (5, 2))]), "real"),
        "one class": (classify("A::t", "test", [mo("s1", 1, (9, 1))]), "unknown"),
        "below": (classify("A::t", "test", [mo("s1", 1, (4, 2))]), "unknown"),
        "not every occurrence": (classify("A::t", "test", [mo("s1", 1, (5, 2)), mo("s2", 2, (1, 1), 3600)]), "unknown"),
        "recurrence stays flaky": (classify("A::t", "test", [mo("s1", 1, (5, 2)), mo("s2", 2, (5, 2), 3 * 86400)]), "flaky"),
        "owned": (classify("A::t", "test", [mo("s1", 1, (5, 2))], manual={"owner": "x"}), "unknown"),
        "off": (classify("A::t", "test", [mo("s1", 1, (5, 2))], rules={"mass_failure_min_tests": 0}), "unknown"),
    }
    cases = dict(cases, mass_failure=None)
    bad = {k: got[0] for k, (got, exp) in mass_cases.items() if got[0] != exp}
    if bad:
        failed.append("mass_failure")
        print(f"FAIL mass_failure: {bad}", file=sys.stderr)
    # rebuild-check on a small fixture: identical, then one occurrence that exists only in out/backlog.json
    import tempfile
    with tempfile.TemporaryDirectory() as fx:
        def rec(job, key, excerpt):
            return {"run_id": job // 10, "job_id": job, "job": "Unit (8.4)", "branch": "7.4", "workflow": "unit-tests.yml",
                    "event": "push", "sha": f"sha{job // 10}", "date": "2026-11-0" + str(job % 9 + 1), "key": key,
                    "kind": "test", "section": "failure", "excerpt": excerpt, "component": "src/X"}
        with open(os.path.join(fx, "failures.jsonl"), "w", encoding="utf-8") as f:
            for r in (rec(11, "A::t", "Idle timeout reached"), rec(21, "A::t", "Idle timeout reached"), rec(31, "B::t", "boom")):
                f.write(json.dumps(r) + "\n")
        jdump(os.path.join(fx, "scan.json"), {})
        ns = argparse.Namespace(dir=fx, repo=None)
        cmd_parse(ns)
        cmd_classify(ns)
        bl = jload(os.path.join(fx, "out", "backlog.json"))
        same = rebuild_diff(fx)
        bid = next(i for i in bl if i.startswith("B::t#"))
        bl[bid]["occurrences"].append(dict(bl[bid]["occurrences"][0], job_id=41, run_id=4))
        jdump(os.path.join(fx, "out", "backlog.json"), bl)
        diff = rebuild_diff(fx)
        # parse carry-over, from failures.jsonl only: job 51 has an attributed record, so its UNATTRIBUTED one goes;
        # cached job 71 now parses as UNATTRIBUTED only (tail log), so its old attributed record stays;
        # job 61 keeps its UNATTRIBUTED record although backlog.json names a test for it (backlog.json is not read)
        un = dict(rec(51, "UNATTRIBUTED Unit (8.4)", "x"), kind="unattributed")
        with open(os.path.join(fx, "failures.jsonl"), "w", encoding="utf-8") as f:
            for r in (rec(51, "C::t", "boom"), un, dict(un, job_id=61, run_id=6), rec(71, "D::t", "boom")):
                f.write(json.dumps(r) + "\n")
        jdump(os.path.join(fx, "backlog.json"), {"E::t#x": {"key": "E::t", "occurrences": [{"job_id": 61}]}})
        jdump(os.path.join(fx, "cache", "jobs", "71.json"), {"id": 71, "run_id": 7, "name": "Unit (8.4)"})
        os.makedirs(os.path.join(fx, "cache", "logs"))
        with open(os.path.join(fx, "cache", "logs", "71.log"), "w", encoding="utf-8") as f:
            f.write("tail only\n")
        cmd_parse(ns)
        carried = sorted((r["job_id"], r["key"]) for r in
                         (json.loads(l) for l in open(os.path.join(fx, "failures.jsonl"), encoding="utf-8")))
    # manual.json: annotate -> manual.json -> classify without out/
    with tempfile.TemporaryDirectory() as fx:
        with open(os.path.join(fx, "failures.jsonl"), "w", encoding="utf-8") as f:
            for r in (rec(11, "A::t", "boom"), rec(21, "B::t", "boom")):
                f.write(json.dumps(r) + "\n")
        jdump(os.path.join(fx, "scan.json"), {})
        ns = argparse.Namespace(dir=fx, repo=None)
        cmd_parse(ns)
        cmd_annotate(argparse.Namespace(dir=fx, match="^A::t#", status="triaged", owner=None, override=None, notes="n1",
                                        append_notes="n2", board="fix-1", fixed_by=None, merged_at=None, fix_commit=None,
                                        all_sigs=False))  # out/ missing: annotate classifies first
        aid = next(i for i in jload(os.path.join(fx, "out", "backlog.json")) if i.startswith("A::t#"))
        saved = jload(os.path.join(fx, "manual.json"))
        import shutil
        shutil.rmtree(os.path.join(fx, "out"))
        cmd_classify(ns)
        a_ = jload(os.path.join(fx, "out", "backlog.json"))[aid]
        round_trip = (sorted(saved) == [aid] and a_["status"] == "triaged" and a_["board"] == "fix-1"
                      and a_["notes"].startswith("n1\n") and a_["notes"].endswith(": n2"))
        # a changed input makes out/ stale: the next reader re-classifies
        jdump(os.path.join(fx, "manual.json"), {**saved, aid: {**saved[aid], "owner": "me"}})
        ensure_out(ns)
        imported = jload(os.path.join(fx, "out", "backlog.json"))[aid]["owner"] == "me"
    # kb_patterns: section 6 rows carry their line number (the candidate brief links the row, it no longer pastes it)
    with tempfile.TemporaryDirectory() as fx:
        with open(os.path.join(fx, "KB.md"), "w", encoding="utf-8") as f:
            f.write("# KB\n## 6. Patterns\n| Signature | a | b |\n|---|---|---|\n| `Idle timeout reached for x` | y | z |\n## 7. Log\n")
        kb_rows = kb_patterns(os.path.join(fx, "KB.md"))
    if [(r[3], r[4]) for r in kb_rows] != [(["Idle timeout reached for x"], 5)]:
        failed.append("kb_patterns")
        print(f"FAIL kb_patterns: got {kb_rows}", file=sys.stderr)
    cases = dict(cases, manual_json=None, untracked_derived=None, kb_patterns=None)
    r = subprocess.run(["git", "-C", here, "ls-files"], capture_output=True, text=True)
    tracked = [f for f in r.stdout.splitlines() if re.search(r"(^|/)(out/|backlog\.json$|BACKLOG\.md$|candidates/)", f)]
    if tracked:
        failed.append("untracked_derived")
        print(f"FAIL untracked_derived: git tracks derived files, e.g. {tracked[:3]}", file=sys.stderr)
    if not (round_trip and imported):
        failed.append("manual_json")
        print(f"FAIL manual_json: round trip {round_trip}, stale out/ re-classified {imported}", file=sys.stderr)
    apply_parser_config({})
    want = [(51, "C::t"), (61, "UNATTRIBUTED Unit (8.4)"), (71, "D::t")]
    cases = dict(cases, rebuild_check=None, parse_carry_over=None)
    if carried != want:
        failed.append("parse_carry_over")
        print(f"FAIL parse_carry_over: expected {want}, got {carried}", file=sys.stderr)
    if same or diff != [bid]:
        failed.append("rebuild_check")
        print(f"FAIL rebuild_check: expected [] and [{bid}], got {same} and {diff}", file=sys.stderr)
    # candidate_fnames: unique names stay as they are; shared ones get the class, then a hash
    it = [(k, {"key": k.split("#")[0], "sig": k.split("#")[1]}, "", [], k.split("#")[0].split("::")[-1])
          for k in ("Symfony\\Component\\X\\Tests\\ATest::testOne#s1", "Symfony\\Component\\X\\Tests\\ATest::testTwo#s1",
                    "Symfony\\Component\\X\\Tests\\BTest::testTwo#s1", "Symfony\\Component\\X\\Tests\\Sub\\BTest::testTwo#s1")]
    names, shared = candidate_fnames(it)
    exp = ["X--testOne--s1.md", "X--ATest--testTwo--s1.md"]
    got = [names[(k, "")] for k, *_ in it]
    cases = dict(cases, candidate_fnames=None)
    if got[:2] != exp or len(set(got)) != 4 or not got[2].startswith("X--BTest--testTwo--s1--") or len(shared) != 3:
        failed.append("candidate_fnames")
        print(f"FAIL candidate_fnames: got {got}, shared {sorted(shared)}", file=sys.stderr)
    # single_branch_noise: class+sig group on 1 branch without re-run pass is noise; 2 branches, re-run or annotation keep it
    def it_(eid, key, sig, br, rid=1, **kw):
        return (eid, {"key": key, "sig": sig, **kw}, "", [{"branch": b, "run_id": rid} for b in br], key.split("::")[-1])
    its = [it_("a", "N\\ATest::t1", "s", ["x:p"]), it_("b", "N\\ATest::t2", "s", ["x:p"]),
           it_("c", "N\\BTest::t1", "s", ["x:p"]), it_("d", "N\\BTest::t2", "s", ["y:q"]),
           it_("e", "N\\CTest::t1", "s", ["x:p"], rid=9), it_("f", "N\\DTest::t1", "s", ["x:p"], owner="me"),
           it_("g", "FATAL boom", "s", ["x:p"]), it_("h", "N\\ETest::t1", "s", ["3.x"])]
    got = sorted(k[0] for k in single_branch_noise(its, {9}, 2, re.compile(DEFAULT_MAINTAINED)))
    cases = dict(cases, single_branch_noise=None)
    if got != ["a", "b", "g"] or single_branch_noise(its, {9}, 0):
        failed.append("single_branch_noise")
        print(f"FAIL single_branch_noise: expected ['a', 'b', 'g'], got {got}", file=sys.stderr)
    print(f"selftest: {len(cases) - len(failed)}/{len(cases)} passed" + (" (expected files rewritten)" if args.update else ""),
          file=sys.stderr)
    if failed:
        raise SystemExit(1)


# ---------------------------------------------------------------- main
def load_repo_config(args):
    """scan.json "repo" and "parser" of this state directory; absent = symfony/symfony."""
    global REPO
    scan = jload(p(args, "scan.json"), {}) or {}
    REPO = scan.get("repo", DEFAULT_REPO)
    apply_parser_config(scan.get("parser") or {})


def apply_parser_config(block):
    """Set CFG and rebuild the rule lists from their defaults (safe to call several times in one process)."""
    global INFRA
    unknown = sorted(set(block) - set(PARSER_OPTIONS) - set(PARSERS))
    unknown += sorted(f"{n}.{k}" for n in PARSERS if isinstance(block.get(n), dict)
                      for k in block[n] if k not in PARSERS[n][1])
    unknown += sorted(f"parsers: {n}" for n in block.get("parsers") or [] if n not in PARSERS)
    if unknown:
        raise SystemExit(f"scan.json parser: unknown option(s) {', '.join(unknown)}")
    CFG.clear()
    CFG.update(block)
    extra_infra = parser_opts("infra").get("infra", [])  # flat list, or the "infra": {"infra": [...]} sub-block
    INFRA_KEYS[:] = list(DEFAULT_INFRA_KEYS) + [tuple(x) for x in extra_infra]
    INFRA = re.compile("|".join(f"(?:{p_})" for p_, _ in INFRA_KEYS))
    REAL_PATTERNS[:] = list(DEFAULT_REAL_PATTERNS) + [tuple(x) for x in CFG.get("real_patterns", [])]
    FLAKY_PATTERNS[:] = list(DEFAULT_FLAKY_PATTERNS) + [tuple(x) for x in CFG.get("flaky_patterns", [])]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", help="state directory holding scan.json (e.g. flaky-scan/symfony); required except for selftest")
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("collect", help="fetch failed runs/jobs/logs with gh")
    c.add_argument("--since", required=True, help="YYYY-MM-DD (inclusive)")
    c.add_argument("--until", required=True, help="YYYY-MM-DD (inclusive)")
    c.add_argument("--workflows", nargs="+", default=WORKFLOWS)
    c.add_argument("--events", nargs="+", default=["push"])
    c.add_argument("--branches", nargs="*", default=[], help="only these branches (default: all)")
    c.add_argument("--refresh", action="store_true", help="re-download logs already cached")
    c.add_argument("--force", action="store_true", help="also re-process runs already in runs.jsonl")
    c.add_argument("--skip-branches", nargs="*", help="default: scan.json out_of_scope_branches")
    c.add_argument("--all-runs", action="store_true",
                   help="list every completed run, green ones included (no logs) -> allruns.jsonl")
    c.add_argument("--reruns", action="store_true",
                   help="runs green after a re-run: fetch the failed jobs of their earlier attempts")
    ex = sub.add_parser("extract", help="cache/logs -> cache/extract/<job>.txt (failure context for agents)")
    ex.add_argument("--context", type=int, default=20)
    ex.add_argument("--max-lines", type=int, default=200)
    ex.add_argument("--refresh", action="store_true")

    i = sub.add_parser("ingest-mcp", help="load GitHub MCP JSON dumps into the cache")
    i.add_argument("files", nargs="+", help="files or globs")
    i.add_argument("--run-id", type=int, help="run id for single-job dumps")
    i.add_argument("--force", action="store_true", help="also re-ingest runs already in runs.jsonl")

    sub.add_parser("parse")
    cl = sub.add_parser("classify")
    cl.add_argument("--repo", help="upstream clone for fix checks (git merge-base --is-ancestor)")
    l = sub.add_parser("link", help="attach related issues/PRs via the search API")
    l.add_argument("--classes", nargs="+", default=["flaky", "unknown"])
    l.add_argument("--refresh", action="store_true")
    l.add_argument("--quick", action="store_true", help="search only the method name")
    l.add_argument("--match", help="only entries whose key matches this regex")
    l.add_argument("--sleep", type=float, default=6.0)
    sub.add_parser("report")
    rs = sub.add_parser("resolve", help="find the failing test of UNATTRIBUTED jobs (annotations / full log)")
    rs.add_argument("--log-urls", help="JSON {job_id: logs_url} e.g. from MCP get_job_logs return_content=false")
    rs.add_argument("--jobs", nargs="*", type=int, help="extra job ids to resolve")
    rs.add_argument("--no-gh", action="store_true", help="do not call gh (annotations / logs endpoints)")
    rs.add_argument("--full-logs", action="store_true",
                    help="also fetch the full log when the tail or annotations named the failure: `all` can only "
                         "attribute a job to a test from a log in cache/")
    rs.add_argument("--skip-branches", nargs="*", help="default: scan.json out_of_scope_branches")
    a = sub.add_parser("annotate", help="set manual fields on one backlog entry")
    a.add_argument("match", help="regex selecting exactly one key")
    a.add_argument("--status", choices=STATUSES)
    a.add_argument("--owner")
    a.add_argument("--override", choices=["", "flaky", "real", "unknown", "infra"])
    a.add_argument("--notes", help="replace the notes")
    a.add_argument("--append-notes", help="add a line '<UTC date>: <text>' to the notes")
    a.add_argument("--board", help="board record, e.g. fix-12")
    a.add_argument("--fixed-by", help="upstream PR number that fixed it")
    a.add_argument("--merged-at", help="merge date of that PR (ISO 8601)")
    a.add_argument("--fix-commit", action="append", metavar="BRANCH=SHA",
                   help="merge commit of the fix on a branch (repeatable)")
    a.add_argument("--all-sigs", action="store_true", help="apply to every entry the regex matches")
    se = sub.add_parser("seen", help="run already classified? / error already seen? / already fixed?")
    se.add_argument("--run", type=int)
    se.add_argument("--job", type=int)
    se.add_argument("--excerpt", help="first error line; matched by signature")
    se.add_argument("--key", help="regex on the test key")
    bf = sub.add_parser("backfill", help="fixed_by from 'fixed by #NNNN' notes (git log in an upstream clone)")
    bf.add_argument("--repo", required=True)
    bf.add_argument("--remote", default="origin")
    bf.add_argument("--branches", nargs="*", default=[], help="extra branches to search")
    bf.add_argument("--refresh", action="store_true")
    pp = sub.add_parser("pipe", help="print the board pipe counts (to_classify, candidates) as JSON")
    pp.add_argument("--kb", help="path to KNOWLEDGE.md (default: KNOWLEDGE.md next to flaky-scan/)")
    cd = sub.add_parser("candidates", help="write candidates/*.md for open flaky/unknown entries")
    cd.add_argument("--kb", help="path to KNOWLEDGE.md (default: KNOWLEDGE.md next to flaky-scan/)")
    sub.add_parser("rebuild-check", help="rebuild backlog.json from the inputs alone in a temp dir; print differing ids")
    st = sub.add_parser("selftest", help="parse selftest/*.log and compare with the expected records")
    st.add_argument("--update", action="store_true", help="rewrite selftest/*.expected.json")
    al = sub.add_parser("all", help="parse + classify + report + candidates")
    al.add_argument("--repo", help="upstream clone for fix checks")
    al.add_argument("--kb", help="path to KNOWLEDGE.md")

    args = ap.parse_args()
    if args.cmd == "selftest":
        return cmd_selftest(args)
    if not args.dir or not os.path.isfile(p(args, "scan.json")):
        ap.error(f"--dir must name a state directory that holds scan.json (got {args.dir!r}); "
                 f"e.g. --dir flaky-scan/symfony. A new repository: create <dir>/scan.json with its \"repo\" first.")
    legacy = [n for n in LEGACY_DERIVED if os.path.exists(p(args, n))]
    if legacy:
        sys.exit(f"{args.dir}: legacy derived files {', '.join(legacy)} (now in out/, git-ignored). Fix: "
                 f"git rm -r --cached --ignore-unmatch {' '.join(p(args, n) for n in legacy)} && rm -r "
                 f"{' '.join(p(args, n) for n in legacy)}; manual fields live in manual.json: if you edited them in "
                 f"backlog.json, re-run `annotate`.")
    load_repo_config(args)
    if getattr(args, "skip_branches", "unset") is None:
        args.skip_branches = (jload(p(args, "scan.json"), {}) or {}).get("out_of_scope_branches", [])
    if args.cmd == "collect":
        scan = jload(p(args, "scan.json"), {}) or {}
        scan.update({"since": min(filter(None, [scan.get("since"), args.since])),
                     "until": max(filter(None, [scan.get("until"), args.until])),
                     "workflows": sorted(set(scan.get("workflows", [])) | set(args.workflows)),
                     "events": sorted(set(scan.get("events", [])) | set(args.events))})
        jdump(p(args, "scan.json"), scan)
    {"collect": cmd_collect, "ingest-mcp": cmd_ingest_mcp, "parse": cmd_parse, "classify": cmd_classify,
     "link": cmd_link, "report": cmd_report, "annotate": cmd_annotate, "resolve": cmd_resolve, "seen": cmd_seen,
     "backfill": cmd_backfill, "candidates": cmd_candidates, "pipe": cmd_pipe, "selftest": cmd_selftest, "all": cmd_all,
     "rebuild-check": cmd_rebuild_check,
     "extract": cmd_extract}[args.cmd](args)


if __name__ == "__main__":
    main()
