#!/usr/bin/env python3
"""Deterministic flaky-test backlog builder for symfony/* GitHub Actions (default: symfony/symfony).

A GitLab project is read when scan.json has a "gitlab" block (gitlab_source.py, no token).
Other repositories use their own state directory (--dir) whose scan.json sets "repo" and,
optionally, a "parser" block (see PARSER_OPTIONS); without them the symfony/symfony behaviour is unchanged.

Pipeline (each step reads/writes files under --dir, so any agent can resume; derived files go to the
git-ignored <dir>/out/, inputs and manual.json are committed):

  collect      gh API  -> cache/runs, cache/jobs, cache/logs   (needs `gh` with repo read access)
  ingest-mcp   GitHub MCP JSON dumps -> same cache             (for agents that only have MCP tools)
  parse        cache/logs -> failures.jsonl + runs.jsonl       (pure, offline; keeps records of jobs not in cache;
                                                               never reads the backlog; --strict drops the records
                                                               a cached full log no longer gives; incremental:
                                                               cache/parse/ keeps each job's records, --full)
  classify     failures.jsonl + manual.json -> out/backlog.json + out/STAMP   (offline; --repo checks fixes)
  link         `gh api search/issues` -> manual.json links (cached in ../.cache/search/<owner>_<repo>/)
  report       out/backlog.json -> out/BACKLOG.md              (pure, offline)
  resolve      UNATTRIBUTED jobs: tail -> annotations -> full log -> none (RESOLVE.md)
  candidates   out/backlog.json -> out/candidates/*.md + README.md (one brief per open flaky candidate)
  annotate     manual fields -> manual.json (+ out/backlog.json)
  claim        board record of a cause or entry -> causes.json / manual.json of origin's main, committed and pushed
  close        entries of a merged fix -> fixed in every manual.json of origin's main, with its fix-log row
  release      a fix that ended unmerged: its board record off the causes and open entries of origin's main
  fix-states   every board record's coarse state -> fix-states.json of origin's main, for the site
  seen         "run already classified? / error already seen? / already fixed?" lookups
  backfill     fixed_by from "fixed by #NNNN" notes (needs --repo, an upstream clone)
  pages        committed scans + board/pages/ -> the public Candidates site (--out; no --dir)
  all          parse + classify + report + candidates
  rebuild-check  out/backlog.json == what the committed inputs alone give (temp dir)?
                 --from-cache: failures.jsonl and runs.jsonl == what today's parser gives from the cached logs?
Readers of out/backlog.json re-classify first when out/STAMP (hash of the inputs + this script) is stale.

Determinism: no wall-clock in outputs, every list is sorted, the time window is
an explicit --since/--until, and network results are cached on disk, so the same
cache always produces byte-identical failures.jsonl and out/ files.
A command that runs for more than 10 s prints a progress line to stderr every 10 s; --quiet turns it off.
Stdlib only (Python >= 3.9).
"""
from __future__ import annotations

import argparse
import collections
import glob
import gzip
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time

PROGRESS_EVERY = 10  # seconds between two progress lines, and before the first one
_ACTIVE_STEPS = []  # the RunStep objects running now, outermost first


class RunStep:
    """`with RunStep(label, total) as st:`, `st.done += 1` per item, `st.note` for more: what the progress line shows.
    The loop only counts; progress_heartbeat prints."""

    def __init__(self, label, total=None):
        self.label, self.total, self.done, self.note = label, total, 0, ""

    def __enter__(self):
        self.start = time.monotonic()
        _ACTIVE_STEPS.append(self)
        return self

    def __exit__(self, *exc):
        _ACTIVE_STEPS[:] = [x for x in _ACTIVE_STEPS if x is not self]

    def text(self, now):
        count = f" {self.done}/{self.total}" if self.total is not None else f" {self.done} done" if self.done else ""
        return f"{self.label}{count}{f' ({self.note})' if self.note else ''}, {now - self.start:.0f} s"


def with_progress(label, items):
    """The items, counted as a RunStep: an item counts as done when the next one is asked for."""
    items = list(items)
    with RunStep(label, len(items)) as st:
        for x in items:
            yield x
            st.done += 1


def with_progress_of(label, total, results):
    """The results of an iterator of `total` items, counted as they come (ordered_map)."""
    with RunStep(label, total) as st:
        for x in results:
            st.done += 1
            yield x


def progress_line(now):
    """The line for the steps running now, or None: nothing runs, or for less than PROGRESS_EVERY seconds."""
    active = list(_ACTIVE_STEPS)
    if not active or now - active[0].start < 0.9 * PROGRESS_EVERY:  # 0.9: the timer starts just before the step
        return None
    return "... " + " > ".join(x.text(now) for x in active)


def progress_heartbeat():
    """Print progress_line to stderr every PROGRESS_EVERY seconds, from a daemon thread: a line also comes while one
    long call blocks the loop. stdout holds results only. Not started under --quiet."""
    def beat():
        while not stop.wait(PROGRESS_EVERY):
            line = progress_line(time.monotonic())
            if line:
                sys.stderr.write(line + "\n")  # one write: never cut by another thread's line
                sys.stderr.flush()
    stop = threading.Event()
    threading.Thread(target=beat, name="progress", daemon=True).start()
    return stop


DEFAULT_REPO = "symfony/symfony"
REPO = DEFAULT_REPO  # overridden by scan.json "repo"
# scan.json "gitlab": {"host": "gitlab.example.org", "forks": true, "delay": 0.5}: `repo` is a project of that GitLab, read
# by gitlab_source.py without a token (README.md, "GitLab"); no such key = GitHub. `forks`: also the pipelines of its
# merge requests that ran in a fork; `delay`: seconds between two requests.
GITLAB = {}
GITLAB_EVENTS = ["merge_request_event", "push", "schedule"]  # scan.json `events` when the key is absent
# Per-repository options, read from scan.json "parser" (all off by default = symfony/symfony behaviour):
#   parsers              log formats to read, from PARSERS (default DEFAULT_PARSERS; see parse_log)
#   <parser name>        {options} of one parser, e.g. "phpunit": {"data_set_in_key": true}
#   data_set_in_key      phpunit: append '@<data set name>' to the test key (maker tests share testExecute)
#   ignore_key_prefixes  phpunit, collision: test classes to ignore, e.g. nested PHPUnit output of a generated app ("App\\")
#   nested_excerpt       phpunit: detail line prefix that wraps a nested PHPUnit run: use the nested error as excerpt
#   ci_errors            turns on the ci_error parser: jobs with no other record use their `##[error]` annotations
#   infra                infra: extra [regex, label] rules
#   real_patterns / flaky_patterns   classify: extra [regex, label] rules, appended to the built-in lists
#   pr_commit_identity / same_commit_rule / single_job_real_commits / single_job_real_jobs   classify (see classify)
#   mass_failure_min_tests   classify: default 5, 0 = off (see classify)
#   recurrence_min_branches  classify: default 4, 0 = off (see classify)
#   drop_flaky_patterns  classify: labels of built-in FLAKY_PATTERNS to drop (too generic for this repo's tests)
#   series_any_job       classify: a series spans jobs (tests sharded across jobs whose split moves)
#   test_paths           candidates: [[class prefix, directory]] to map a test class to its file (default src/<class>.php)
#   component_regex      candidates: regex on the key whose group 1 names the component in candidate file names
#   sig_rules            signatures: extra [regex, replacement] rows, applied before SIG_RULES (random names of this repo)
#   report_root          JUnit reports: regex removed from the start of a test's file path (the runner's checkout)
#   report_max_failures  JUnit reports: failures kept per job, the first ones (default all): a broken change can fail
#                        thousands of tests; keep it above scan.json `broken_run_max_entries`, which leaves such runs out
# The flat phpunit/infra keys are kept for existing scan.json files; a parser sub-block overrides them.
PARSER_OPTIONS = ("parsers", "data_set_in_key", "ignore_key_prefixes", "nested_excerpt", "ci_errors", "infra",
                  "real_patterns", "flaky_patterns", "test_paths", "component_regex",
                  "pr_commit_identity", "same_commit_rule", "single_job_real_commits", "single_job_real_jobs",
                  "series_min_runs", "recurrence_min_hours", "recurrence_min_branches", "maintained_branches_regex",
                  "mass_failure_min_tests", "series_any_job", "drop_flaky_patterns", "sig_rules", "report_root",
                  "report_max_failures")
DEFAULT_MAINTAINED = r"^(main|master|\d+\.(\d+|x))$"  # release / maintained branches (7.4, 1.x, 3.x, main)
CFG = {}
WORKFLOWS = ["unit-tests.yml", "integration-tests.yml", "windows.yml"]
# Manual fields (set with annotate/link/backfill; stored in manual.json and copied into backlog.json by classify).
MANUAL_FIELDS = ("status", "owner", "notes", "classification_override", "fixed_by", "board", "cause")
MANUAL_DEFAULTS = {"status": "new", "fixed_by": {}}
# manual.json (one object per entry id, defaults left out): MANUAL_FIELDS + search links + links_searched (UTC date of
# the last `link` search of the entry: an entry whose search found nothing is not searched again, `link --refresh`
# does) + fix_check.regressed_runs of the commit check (it needs an upstream clone to recompute; open_branches and the
# date fallback's runs are recomputed by every classify) + `suggested`, rule T's result (it needs a clone too; see
# suggestions).
MANUAL_KEYS = MANUAL_FIELDS + ("links", "links_searched")
MANUAL_KEY_DEFAULTS = {**MANUAL_DEFAULTS, "links": [], "links_searched": ""}
# causes.json (committed, per state directory): cause slug -> CAUSE_FIELDS. A flaky entry names its cause in
# manual.json (`annotate --cause`); the Candidates site shows one card per cause (groups.json, `candidates`).
CAUSE_SLUG = re.compile(r"^[a-z0-9-]{1,40}$")
# scan.json "inherit_decisions_from": a sibling state directory of the same repository whose human decisions this one
# takes (pr/ names "symfony": the same test#sig failing in pull-request runs and in push runs is one test to triage).
# An entry with none of DECISION_FIELDS in this directory's manual.json takes INHERIT_FIELDS from the sibling's
# manual.json entry of the same id, when that one has a decision, and is marked `inherited_from`. Inherited fields are
# never written to this directory's manual.json; an annotate that changes one of them makes them all its own.
# The sibling's causes.json is read under this directory's (load_causes), so an inherited cause keeps its card.
DECISION_FIELDS = ("status", "classification_override", "fixed_by", "board", "cause")
INHERIT_FIELDS = DECISION_FIELDS + ("owner",)
# actionable*: the verdict of a CI environment card (`cause --actionable`); actionable_on is set by the command, never typed.
ACTIONABLE_FIELDS = ("actionable", "actionable_by", "actionable_why", "actionable_on")
CAUSE_FIELDS = ("title", "mechanism", "evidence", "fix_idea", "board", "ticket") + ACTIONABLE_FIELDS
# Classes fixed in the test code: a state leak takes a flaky entry's path (candidate file, cause card, fixer gate).
TEST_CLASSES = ("flaky", "state-leak")
LINK_CLASSES = TEST_CLASSES + ("unknown",)  # link --classes default: the entries a fixer may take
BOARD_ID = re.compile(r"^[a-z]+-\d+(?:-[a-z0-9]+)*$")  # fix-12, ux-03, mb-01, fix-02-sqlcommon
STATUSES = ("new", "triaged", "reported", "fix-proposed", "fixed", "regressed", "wontfix", "not-flaky")
OPEN_STATUSES = ("new", "triaged", "fix-proposed", "regressed")  # fix-proposed: the reviewer still reads the brief
# kinds whose excerpt is noise (log tails, timings): one signature per key
CONSTANT_SIG_KINDS = ("unattributed", "timeout", "infra", "setup", "breakage")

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
SECTION = re.compile(r"^(?:There (?:was|were) \d+|\d+ tests? triggered \d+(?: PHPUnit| PHP)?) (failures?|errors?|deprecations?|notices?|risky tests?|warnings?|skipped tests?|incomplete tests?):")
IGNORED_SECTIONS = ("skipped test", "incomplete test")  # PHPUnit -v lists them; they are not failures
# sections that list no test failure: the kind of each of their records, read from `section` in failures.jsonl too
SECTION_KINDS = {"deprecation": "deprecation", "notice": "notice"}
DEPRECATION_WORDING = re.compile(r"deprecat|should either be compatible", re.I)
NOTICE_REASON = "PHPUnit or PHP notice: raised by the test's code on every run, not a failure"
# PHPUnit lists these under its risky tests and warnings, but they are remarks on the test's code: kind `notice` too.
# The other messages of these sections can be the failure itself (`This test was aborted after 300 seconds`): kind `test`.
NOTICE_SECTIONS = ("risky", "warning")
NOTICE_WORDING = re.compile(r"#\[Covers\*\] and #\[Uses\*\] attributes do not have an effect when the #\[CoversNothing\]"
                            r"|Test code or tested code did not remove its own (?:error|exception) handlers")
# the data set after the test name, read from the end of TEST_ID; the name may hold quotes, so it runs up to the data
# dump or the end of the line:
#   ` with data set "name" ('arg', …)`, ` with data set #3 (…)`   PHPUnit up to 12.4
#   `@name with data ('arg', …)`, `#3 with data (…)`              PHPUnit 12.5 and later
DATA_SET = re.compile(r' with data set (?:"(?P<old>.*?)"(?= \(|\s*$)|"(?P<cut>(?:[^"\\]|\\.)*)"|#(?P<old_n>\d+))'
                      r'|@(?P<new>\S.*?)(?= with data \(|\s*$)|#(?P<new_n>\d+)(?= with data \(|\s*$)')
DATA_PROVIDER = re.compile(r"The data provider specified for (?P<cls>[\w\\]+)::(?P<meth>\w+) is invalid")
# `php artisan test` (nunomaduro/collision): class state header, failed test line of the listing, failure block header
COLLISION_CLASS = re.compile(r"^\s+(?:PASS|FAIL|WARN|TODO|DEPR|RISK|NOTI|SKIP)\w*\s+([A-Za-z_]\w*\\[\w\\]+)\s*$")
COLLISION_TEST = re.compile(r"^\s+⨯\s+(\S.*?)(?:\s+\d+(?:\.\d+)?s)?\s*$")
COLLISION_BLOCK = re.compile(r"^\s+FAILED\s+(\S.*?)(?:\s{2,}(\w+))?\s*$")
COLLISION_DATA_SET = " with data set"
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
    # what could not be reached is named: "Could not get class storage for X" is the application's own error
    (r"Could not (?:set up|count|send|get|ack|acknowledge|reject)\b[^.]*\b(?:messages?|transport|queue|stream|response)\b",
     "external service / transport race"),
    (r"filemtime|touch\(|is not fresh", "filesystem timing"),
    # `false is true` says nothing alone: it counts for a test method whose class or name speaks of time or freshness
    (r"^[^@ ]*(?:pause|sleep|elapsed|expir|outdated|lifetime|retryafter|(?<!re)fresh|configcache|(?-i:Ttl|TTL))[^@ ]*(?:@.*)? "
     r".*false is true", "assertion on time or freshness"),
    (r"two arrays are identical|actual size \d+ matches expected size", "ordering / leftover state"),
]
DEFAULT_INFRA_KEYS, DEFAULT_REAL_PATTERNS, DEFAULT_FLAKY_PATTERNS = tuple(INFRA_KEYS), tuple(REAL_PATTERNS), tuple(FLAKY_PATTERNS)
# Rule D of the suggested verdicts (suggest_d): PHP and SQL engine errors, which a code change makes and a rerun does
# not cure. An assertion message alone matches none; scan.json `suggest_real_patterns` adds [regex, label] rows.
SUGGEST_REAL_PATTERNS = [
    (r"\b(?:Class|Interface|Trait|Enum) \"?[\w\\]+\"? not found", "class, interface, trait or enum not found"),
    (r"Call to undefined (?:function|method)|Undefined (?:class )?constant", "undefined function, method or constant"),
    (r"Unknown named parameter|Too few arguments to (?:function|method)", "unknown named parameter or too few arguments"),
    # PHP's TypeError names the function (`Foo::bar(): `); a JS TypeError does not
    (r"\bTypeError\b.*?\w\(\): |must be of type .+? given", "type error"),
    (r"is not a valid backing value for enum", "invalid enum value"),
    (r"SQLSTATE\[(?:42S02|42S22|42P01|42703)\]|no such (?:table|column)", "missing table or column"),
    (r"\bParseError\b|syntax error, unexpected|SQLSTATE\[42601\]|SQL syntax|near \"[^\"]*\": syntax error",
     "PHP or SQL syntax error"),
]
# Playwright summary statuses: a test listed under "N flaky" failed, then passed on retry.
RETRIED_REASON = "passed on Playwright retry (listed as flaky)"


# ---------------------------------------------------------------- helpers
def on_gitlab():
    return bool(GITLAB)


def passed_ids(ledger):
    """What `passed_on_rerun` looks up, from the runs.jsonl rows: the runs that ended green after a re-run (GitHub), or
    the failed jobs whose last attempt passed (GitLab, `passed_on_retry_job_ids`: one job is retried alone, so the run's
    end says nothing about it: a retried test can pass in a pipeline that failed elsewhere)."""
    if on_gitlab():
        return {j for r in ledger.values() for j in r.get("passed_on_retry_job_ids") or []}
    return {rid for rid, r in ledger.items() if r.get("conclusion") == "success"}


def passed_on_rerun(o, passed):
    """Did this occurrence's job pass afterwards on the same commit? `passed`: passed_ids()."""
    return o["job_id" if on_gitlab() else "run_id"] in passed


def p(args, *parts):
    return os.path.join(args.dir, *parts)


def sibling_dir(args):
    """The state directory named by scan.json "inherit_decisions_from" (next to this one), or None."""
    name = (jload(p(args, "scan.json"), {}) or {}).get("inherit_decisions_from") or ""
    if not name:
        return None
    if not re.fullmatch(r"[\w-][\w.-]*", name):
        sys.exit(f"scan.json inherit_decisions_from: {name!r} is not a state directory name")
    return os.path.join(os.path.dirname(os.path.abspath(args.dir)), name)


def has_decision(m):
    """Does a manual.json entry hold a human decision (one of DECISION_FIELDS off its default)?"""
    return any(m.get(f) not in (None, "", {}, MANUAL_DEFAULTS.get(f, "")) for f in DECISION_FIELDS)


def load_causes(args):
    """causes.json of the state dir, over the sibling's (inherit_decisions_from) when it has one."""
    sib = sibling_dir(args)
    base = (jload(os.path.join(sib, "causes.json"), {}) or {}) if sib else {}
    return {**base, **(jload(p(args, "causes.json"), {}) or {})}


def is_ci(e):
    """A CI entry: class `infra` (override included) or kind `fatal`. It joins a CI environment card, fixed outside the
    tests."""
    return (e.get("classification_override") or e["classification"]) == "infra" or e["kind"] == "fatal"


def card_type(e):
    """What a cause holds when this entry joins it: `ci`, `flaky` or `state-leak`; None for an entry no card holds."""
    cls = e.get("classification_override") or e["classification"]
    return "ci" if is_ci(e) else cls if cls in TEST_CLASSES else None


def outp(args, *parts):
    """Derived files (backlog.json, BACKLOG.md, candidates/): git-ignored <dir>/out/, rebuilt from the inputs."""
    return p(args, "out", *parts)


STAMP_INPUTS = ("failures.jsonl", "runs.jsonl", "allruns.jsonl", "scan.json", "manual.json")
LEGACY_DERIVED = ("backlog.json", "BACKLOG.md", "candidates")


def inputs_hash(args):
    """sha1 of the inputs of out/backlog.json and of this script (a code change can change the classification)."""
    import hashlib
    h = hashlib.sha1()
    sib = sibling_dir(args)
    for path in ([p(args, n) for n in STAMP_INPUTS] + ([os.path.join(sib, "manual.json")] if sib else [])
                 + [os.path.abspath(__file__)]):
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


def ensure_out(args, keep_inputs=False):
    """Re-classify when out/backlog.json is missing or older than the inputs (STAMP differs).
    keep_inputs: classify without saving manual.json or the STAMP (rebuild-check reads the state dir only).
    args.classified: the caller has just classified this directory that way (`pages`), nothing to check."""
    if getattr(args, "classified", False):
        return
    try:
        with open(outp(args, "STAMP"), encoding="utf-8") as f:
            fresh = f.read().strip() == inputs_hash(args) and os.path.exists(outp(args, "backlog.json"))
    except OSError:
        fresh = False
    if not fresh:
        print("out/ is missing or older than the inputs: running classify first", file=sys.stderr)
        cmd_classify(argparse.Namespace(**{**vars(args), "repo": None, "keep_inputs": keep_inputs}))


UMASK = os.umask(0)
os.umask(UMASK)  # read once, before any thread: jdump gives its temp file the mode open() would


def jdump(path, data):
    """Write `path` atomically. The temp file is unique, so parallel writers of one path never share it."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    try:
        os.chmod(tmp, 0o666 & ~UMASK)
        with open(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1, sort_keys=True, ensure_ascii=False)
            f.write("\n")
    except BaseException:
        os.unlink(tmp)
        raise
    os.replace(tmp, path)


def jload(path, default=None):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


_GH_ESCAPE_FLAG = None


def gh_escape_flag():
    """["--allow-escape-sequences"] when this gh knows the flag (newer versions refuse to print job logs with ANSI
    colours without it; older ones, e.g. 2.89 in a cloud container, reject the flag itself), else []."""
    global _GH_ESCAPE_FLAG
    if _GH_ESCAPE_FLAG is None:
        try:
            r = subprocess.run(["gh", "api", "--help"], capture_output=True, text=True)
            _GH_ESCAPE_FLAG = ["--allow-escape-sequences"] if "--allow-escape-sequences" in r.stdout + r.stderr else []
        except OSError:
            _GH_ESCAPE_FLAG = []
    return _GH_ESCAPE_FLAG


class GhRetryable(RuntimeError):
    """A gh call that failed for a reason that passes (rate limit, 5xx) and still failed after the retries: the caller
    must not record its target as done (fetch_runs does not save the run), so the next collect tries it again.
    A plain RuntimeError is permanent (404, 410 Gone: logs expired)."""


_GH_LOCK = threading.Lock()
_gh_calls = {}
GH_MAX_WAIT = 3700  # longest total wait for a primary rate-limit reset in one gh() call, s (a window is one hour)


def gh_resource(argv):
    """The rate-limit resource a `gh api` call counts against: graphql, search or core."""
    if argv[:1] == ("graphql",):
        return "graphql"
    return "search" if any(str(a).startswith("search/") for a in argv) else "core"


def rate_limit(resource):
    """`resources.<resource>` of `gh api rate_limit` ({limit, remaining, reset}); the call costs no quota. It runs gh
    directly, never through gh(), so it is not counted nor retried. None when it fails."""
    try:
        r = subprocess.run(["gh", "api", "rate_limit", "--jq", f".resources.{resource}"], capture_output=True, text=True)
        return json.loads(r.stdout) if r.returncode == 0 else None
    except (OSError, ValueError):
        return None


def throttle(resource, every=100, floor=200):
    """Every `every` gh() calls on `resource` (core or graphql), check its quota and sleep until the reset when fewer
    than `floor` calls are left. gh() also waits for the reset when a call hits the limit: this only keeps the parallel
    calls of collect from running into it together."""
    with _GH_LOCK:
        _gh_calls[resource] = n = _gh_calls.get(resource, 0) + 1
    if n % every:
        return
    q = rate_limit(resource)
    if q and q.get("remaining", floor) < floor:
        wait = max(0, int(q.get("reset", 0)) - int(time.time())) + 5
        print(f"rate limit ({resource}): {q.get('remaining')} left, sleeping {wait}s", file=sys.stderr)
        time.sleep(min(wait, GH_MAX_WAIT))


def gh(*argv, raw=False):
    """`gh api <argv>`: stdout (bytes when raw). A primary rate limit waits for the reset of the call's resource (at most
    GH_MAX_WAIT in all), a secondary one backs off 60 s, 120 s, ...; 5xx answers back off 10 s, 20 s, ... These failing
    after the retries raise GhRetryable; any other failure RuntimeError (permanent)."""
    # the parser strips the ANSI colours of PHPUnit output
    cmd = ["gh", "api", *gh_escape_flag(), *argv]
    resource = gh_resource(argv)
    if resource != "search":  # `link` paces its search calls itself
        throttle(resource)
    waited, err = 0, ""
    for attempt in range(6):
        r = subprocess.run(cmd, capture_output=True, text=not raw)
        if r.returncode == 0:
            return r.stdout
        err = r.stderr if not raw else r.stderr.decode(errors="replace")
        low = err.lower()
        if "secondary rate limit" in low or "abuse" in low:
            print(f"secondary rate limit ({resource}): sleeping {60 * (attempt + 1)}s", file=sys.stderr, flush=True)
            time.sleep(60 * (attempt + 1))
            continue
        if "rate limit" in low:
            q = rate_limit(resource)
            wait = max(0, int(q.get("reset", 0)) - int(time.time())) + 5 if q else 60
            if waited + wait > GH_MAX_WAIT:
                break
            print(f"rate limit ({resource}) hit: sleeping {wait}s until the reset", file=sys.stderr)
            time.sleep(wait)
            waited += wait
            continue
        if re.search(r"HTTP 5\d\d|\b50[234]\b", err):
            print(f"GitHub server error ({resource}): trying again in {10 * (attempt + 1)}s", file=sys.stderr, flush=True)
            time.sleep(10 * (attempt + 1))
            continue
        raise RuntimeError(f"{' '.join(cmd)} failed: {err.strip()[:300]}")
    raise GhRetryable(f"{' '.join(cmd)} failed after retries: {err.strip()[:300]}")


def clean(line):
    return ANSI.sub("", TS.sub("", line.rstrip("\r\n")))


SIG_RULES = [
    (re.compile(r"https?://[^\s\"']+"), "<url>"),
    (re.compile(r"\b[A-Za-z]:\\[^\s\"'():]*|(?<![\w\\.])/(?:[\w.\-]+/)+[\w.\-]*"), "<path>"),
    # a relative path on Windows, `src\Foo.php`, as `src/Foo.php`; the extension tells it from a class name
    (re.compile(r"(?<![\w\\/.$:%-])\w[\w.-]*(?:\\[\w.-]+)+\.(?:php|phpt|inc|phar|json|xml|ya?ml|neon|twig|html|txt|js|ts|css"
                r"|lock|dist|ini)\b"), lambda m: m.group(0).replace("\\", "/")),
    (re.compile(r"\b(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}\b"), "<hex>"),
    (re.compile(r"\b0x[0-9a-fA-F]+\b"), "<hex>"),
    (re.compile(r"\b\d+(?:\.\d+)?\s?(?:ms|s|sec|seconds?|minutes?)\b"), "<dur>"),
    (re.compile(r":\d{2,5}\b"), ":<port>"),
    (re.compile(r"#\d+"), "#<n>"),
    (re.compile(r"\d+(?:\.\d+)?"), "<n>"),
    (re.compile(r"\s+"), " "),
]


DEFAULT_SIG_RULES = tuple(SIG_RULES)


def normalise(text):
    for rx, sub_ in SIG_RULES:
        text = rx.sub(sub_, text)
    return text.strip()


def test_kind(section, excerpt):
    """Kind of a Class::method record: its section's kind, `notice` for a NOTICE_WORDING remark, else `test`."""
    if section in NOTICE_SECTIONS and NOTICE_WORDING.match(excerpt or ""):
        return "notice"
    return SECTION_KINDS.get(section, "test")


def subject_kind(key, section, excerpt):
    """Kind of a record whose subject is not Class::method: its section's kind, else `test` for a .phpt file, a test
    class (setUpBeforeClass, tearDown) or a PHP warning at file.php:line not worded as a deprecation, else
    `deprecation` (a deprecation source)."""
    if section in SECTION_KINDS:
        return SECTION_KINDS[section]
    if key.endswith(".phpt") or re.fullmatch(r"[\w/]+Test", key) or (
            re.search(r"\.php:\d+$", key) and not DEPRECATION_WORDING.search(excerpt or "")):
        return "test"
    return "deprecation"


def sig_of(kind, excerpt):
    """Error signature: sha1 of the normalised excerpt (constant for noisy kinds)."""
    import hashlib
    basis = kind if kind in CONSTANT_SIG_KINDS else normalise(excerpt or "")
    return hashlib.sha1(basis.encode("utf-8")).hexdigest()[:8]


def branch_version(b):
    m = re.match(r"^(\d+)\.(\d+)$", b or "")
    if not m and on_gitlab():  # 11.5.x = 11.5, and 11.x comes after every 11.<n>.x
        x = re.match(r"^(\d+)\.(?:(\d+)\.)?x$", b or "")
        if x:
            return int(x.group(1)), int(x.group(2) or 98)
    return (int(m.group(1)), int(m.group(2))) if m else (99, 99)  # 8.x / main: newest


def job_url(run_id, job_id, project=None):
    if on_gitlab():
        return f"https://{GITLAB['host']}/{project or REPO}/-/jobs/{job_id}"
    return f"https://github.com/{REPO}/actions/runs/{run_id}/job/{job_id}"


def load_ledger(args):
    path = p(args, "runs.jsonl")
    if not os.path.exists(path):
        return {}
    return {r["run_id"]: r for r in (json.loads(l) for l in open(path, encoding="utf-8") if l.strip())}


RUN_FIELDS = ("branch", "workflow", "event", "sha", "date", "base", "project")
# GitLab rows of runs.jsonl only: the parent pipeline, the failed jobs whose last attempt passed, and the pipeline's
# `updatedAt` when it was read (another value now = a retry since: `collect` reads it again).
GITLAB_ROW_FIELDS = ("project", "parent", "passed_on_retry_job_ids", "updated_at")
JOB_FIELDS = ("job_id", "run_id", "job")
FAILURE_HEAD = ("key", "sig", "kind", "section", "component")
UNKNOWN_RUN_VALUES = (None, "", "?")


def load_failures(args):
    """failures.jsonl as one record per (failure, job). A failure line (it has "jobs") gives one record per job id:
    its own fields, the job's line and the run's fields from runs.jsonl; the records come sorted as parse sorts
    them. A line with a key and no "jobs" is a whole record already (the layout before 2026-12-14)."""
    path = p(args, "failures.jsonl")
    if not os.path.exists(path):
        return []
    whole, failures, jobs = [], {}, {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            o = json.loads(line)
            if o.get("section") in SECTION_KINDS or o.get("kind") == "deprecation":  # stored before these kinds
                o["kind"] = subject_kind(o["key"], o.get("section"), o.get("excerpt"))
            elif o.get("kind") == "test":
                o["kind"] = test_kind(o.get("section"), o.get("excerpt"))
            if "jobs" in o:
                ids = o.pop("jobs")
                failures.setdefault(json.dumps(o, sort_keys=True), (o, set()))[1].update(ids)
            elif "key" in o:
                whole.append(o)
            elif jobs.setdefault(o["job_id"], o) != o:
                sys.exit(f"{path}: two different lines for job {o['job_id']}")
    if not failures:
        return whole
    ledger, runs, recs = load_ledger(args), {}, whole
    for fields, ids in failures.values():
        for jid in ids:
            job = jobs.get(jid)
            if job is None:
                sys.exit(f"{path}: {fields['key']}#{fields['sig']} names job {jid}, which has no job line")
            rid = job["run_id"]
            if rid not in runs:
                row = ledger.get(rid)
                if row is None:
                    sys.exit(f"{path}: job {jid} is of run {rid}, which runs.jsonl does not list "
                             "(the two files go together)")
                runs[rid] = {k: row[k] for k in RUN_FIELDS if k in row and (k != "base" or row[k])}
            recs.append({**job, **runs[rid], **fields})
    recs.sort(key=lambda r: (r["key"], r["sig"], r["run_id"], r["job_id"]))
    return recs


def write_failures(args, recs):
    """Write failures.jsonl from one record per (failure, job): a line per distinct failure (key, sig, kind,
    section, component, excerpt) with the ids of its jobs last, then a line per job. The run fields are left to
    runs.jsonl, written first (write_ledger); a record that knows a run field value runs.jsonl does not hold
    stops the write."""
    path = p(args, "failures.jsonl")
    ledger, jobs, failures = load_ledger(args), {}, {}
    for r in recs:
        row = ledger.get(r["run_id"], {})
        for k in RUN_FIELDS:
            if r.get(k) not in UNKNOWN_RUN_VALUES and r[k] != row.get(k):
                sys.exit(f"{path}: job {r['job_id']} has {k} {r[k]!r}, runs.jsonl has {row.get(k)!r} for run "
                         f"{r['run_id']}: not written")
        job = {k: r[k] for k in JOB_FIELDS}
        if jobs.setdefault(r["job_id"], job) != job:
            sys.exit(f"{path}: job {r['job_id']} has two runs or two names ({jobs[r['job_id']]} and {job}): not written")
        rest = {k: v for k, v in r.items() if k not in RUN_FIELDS and k not in JOB_FIELDS}
        fields = {**{k: rest.pop(k) for k in FAILURE_HEAD if k in rest}, **{k: rest[k] for k in sorted(rest)}}
        failures.setdefault(json.dumps(fields, ensure_ascii=False), (fields, set()))[1].add(r["job_id"])
    with open(path, "w", encoding="utf-8") as f:
        for text, (fields, ids) in sorted(failures.items(), key=lambda kv: (kv[1][0]["key"], kv[1][0]["sig"], kv[0])):
            f.write(json.dumps({**fields, "jobs": sorted(ids)}, ensure_ascii=False) + "\n")
        for jid in sorted(jobs):
            f.write(json.dumps(jobs[jid], ensure_ascii=False) + "\n")


def short_job(name):
    return name.replace("Unit Tests ", "unit ").strip()


def run_url(run_id, project=None):
    """`project`: the fork a GitLab pipeline ran in (the run's `project`), when it is not `repo`."""
    if on_gitlab():
        return f"https://{GITLAB['host']}/{project or REPO}/-/pipelines/{run_id}"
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


def pr_list(args, label):
    """The PRs whose head label is `label` (`owner:branch`), oldest first, via `pulls?head=` (fork PR runs have an
    empty `pull_requests`). Cached in cache/prs/<sanitized label>-<sha1(label)[:8]>.json. None when the label has
    no owner or the call fails."""
    import hashlib
    if ":" not in (label or ""):
        return None
    tag = hashlib.sha1(label.encode()).hexdigest()[:8]  # abc:fix/foo and abc:fix_foo sanitize to the same name
    path = p(args, "cache", "prs", re.sub(r"[^\w.-]", "_", label) + f"-{tag}.json")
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
    return prs


def pr_base(prs, created_at=""):
    """Base branch from pr_list(): when the label was reused, the latest PR opened before the run wins. None when
    unknown."""
    before = [x for x in prs or [] if not created_at or x["created_at"] <= created_at] or prs
    return before[-1]["base"] if before else None


def own_head(branch):
    """The run's branch with the `<owner>:` of a PR opened from this repository dropped; a fork's head keeps its owner,
    so its name is never one of this repo's branches."""
    own = REPO.split("/")[0] + ":" if REPO else None
    return branch[len(own):] if own and (branch or "").startswith(own) else branch


def out_of_scope(skip, branch, base=None):
    """scan.json out_of_scope_branches: the PR base is listed, or the run's own branch is (a push, or the head of a
    PR opened from this repository, `<owner>:<branch>`). A fork's head never matches: its name is not this repo's."""
    return (base is not None and base in skip) or own_head(branch) in skip


def skip_run(args, r):
    return out_of_scope(args.skip_branches, run_branch(r), r.get("base"))


def add_bases(args, runs):
    """Set the PR base of every pull_request run of `runs` (a list, returned). Each label is looked up once, the
    lookups `--jobs` at a time (ordered_map); cache/prs/ files as a sequential run writes them."""
    labels = list(dict.fromkeys(run_branch(r) for r in runs if r.get("event") == "pull_request"))
    prs = dict(zip(labels, with_progress_of("PR bases", len(labels), ordered_map(
        lambda label: pr_list(args, label), labels, getattr(args, "jobs", 1) or 1))))
    for r in runs:
        if r.get("event") == "pull_request":
            r["base"] = pr_base(prs[run_branch(r)], r.get("created_at", ""))
    return runs


def save_run(args, r):
    if on_gitlab():  # a run of gitlab_source.run_of
        jdump(p(args, "cache", "runs", f"{r['id']}.json"), {k: r[k] for k in (
            "id", "workflow", "branch", "event", "sha", "created_at", "conclusion", "base") + GITLAB_ROW_FIELDS if r.get(k)})
        return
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


def raw_log_lines(args, job_id):
    """The raw lines of a cached log, as read_log(...).splitlines() gives them, read as a stream."""
    path = log_file(args, job_id)
    if not path:
        return
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8", errors="replace") as f:
        for raw in f:  # universal newlines, as read(); then splitlines() of each piece = splitlines() of the whole
            yield from raw.splitlines()


def log_lines(args, job_id):
    """The cleaned lines of a cached log, split as parse_log(read_log(...)) splits them, but read as a stream: no copy
    of the whole text, and equal lines share one string (a runaway log of pr/ repeats 833 distinct lines 11 million
    times: 5.5 GB as text and lists, ~0.2 GB this way)."""
    seen, out = {}, []
    for l in raw_log_lines(args, job_id):
        c = clean(l)
        out.append(seen.setdefault(c, c))
    return out


def save_job(args, run_id, job_id, name, content, original_lines=None, full=False, fmt=None):
    """Store a job log (gzip); keep the longest copy if one already exists. full: the content is the whole job log
    (`gh api …/logs` or its signed URL, by collect and resolve), recorded as `"full": true` in the job meta so that
    `resolve` reuses it (full_log_marked). ingest-mcp stores tails: never full. fmt "junit": the content is the job's JUnit
    report, not its log ("" when it has none)."""
    log_path = p(args, "cache", "logs", f"{job_id}.log.gz")
    lines = content.count("\n") + 1
    meta_path = p(args, "cache", "jobs", f"{job_id}.json")
    old = jload(meta_path)
    if old and old.get("log_lines", 0) >= lines:
        if full and old.get("log_lines") == lines and not old.get("full"):
            jdump(meta_path, {**old, "full": True})  # the copy already stored is that full log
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
        **({"full": True} if full else {}), **({"format": fmt} if fmt else {}),
    })


def full_log_marked(args, job_id):
    """True when the job meta says its cached log is a full download ("full": true). A meta without the marker
    (written before 2026-12-09, or by ingest-mcp) may hold an MCP tail: not trusted, `resolve` downloads the log once
    more and marks it."""
    return bool((jload(p(args, "cache", "jobs", f"{job_id}.json")) or {}).get("full"))


# ---------------------------------------------------------------- collect (gh)
def zip_job_key(name):
    """A job name as it can be matched with its file in a run's log zip: the zip names a job's whole log
    `<n>_<job name>.txt` with `/` written `_` (`Unit Tests - PHP 8.2 6/8` -> `39_Unit Tests - PHP 8.2 6_8.txt`); other
    characters may be changed too, so only letters and digits are compared."""
    return re.sub(r"[^0-9a-z]+", "", name.lower())


def log_text(data):
    """Bytes of a job log as text, the way `gh api …/logs` read with text=True gives it (universal newlines), so a log
    taken from the run zip is stored byte for byte as the per-job download would be."""
    return data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")


def zip_logs(run_id, attempt, jobs):
    """The logs of `jobs` (failed jobs of one run attempt) from that attempt's log zip: one REST call for all of them
    (`runs/<id>/attempts/<n>/logs`) instead of one per job. {job id: text, or the RuntimeError of its fallback}. A job
    whose file is not found once in the zip's root (name changed, truncated or shared), or every job when the zip call
    fails, is fetched alone (`jobs/<id>/logs`), here: the caller's worker never waits on another task."""
    import io
    import zipfile
    files = {}
    try:
        z = zipfile.ZipFile(io.BytesIO(gh(f"repos/{REPO}/actions/runs/{run_id}/attempts/{attempt}/logs", raw=True)))
        root = {}
        for n in z.namelist():
            m = re.fullmatch(r"\d+_(.*)\.txt", n)
            if m:
                root.setdefault(zip_job_key(m.group(1)), []).append(n)
        files = {j["id"]: root[k][0] for j in jobs if len(root.get(k := zip_job_key(j["name"]), [])) == 1}
    except (RuntimeError, zipfile.BadZipFile) as e:
        print(f"  ! run {run_id} attempt {attempt}: log zip not used, job by job: {scrub(str(e))[:200]}", file=sys.stderr)
    out = {}
    for j in jobs:
        if j["id"] in files:
            out[j["id"]] = log_text(z.read(files[j["id"]]))
            continue
        try:
            out[j["id"]] = gh(f"repos/{REPO}/actions/jobs/{j['id']}/logs")
        except RuntimeError as e:
            out[j["id"]] = e
    return out


FAILED_JOBS_GQL = """query($ids: [ID!]!) { nodes(ids: $ids) { ... on WorkflowRun { databaseId checkSuite {
  checkRuns(first: 100, filterBy: {checkType: LATEST, conclusions: [FAILURE]}) { pageInfo { hasNextPage } nodes { databaseId name } }
} } } }"""


def failed_jobs_graphql(runs, batch=50):
    """The failed jobs of the latest attempt of `runs` (REST run objects, with their `node_id`), `batch` runs per GraphQL
    query: {run id: [{id, name, conclusion}]}. A check run's databaseId is its job id, its name the job name. This takes
    the job lists off the REST quota (GraphQL has its own). A run missing from the result (no node_id, more than 100
    failed jobs, a query that failed) is listed over REST by the caller."""
    got, ids = {}, [r for r in runs if r.get("node_id")]
    for i in with_progress("failed job lists", range(0, len(ids), batch)):
        argv = ["graphql", "-f", f"query={FAILED_JOBS_GQL}"]
        for r in ids[i:i + batch]:
            argv += ["-f", f"ids[]={r['node_id']}"]
        try:
            nodes = (json.loads(gh(*argv)).get("data") or {}).get("nodes") or []
        except (RuntimeError, ValueError) as e:
            print(f"  ! GraphQL job lists of {len(ids[i:i + batch])} runs failed, REST instead: {scrub(str(e))[:200]}",
                  file=sys.stderr)
            continue
        for n in nodes:
            cr = ((n or {}).get("checkSuite") or {}).get("checkRuns")
            if not cr or (cr.get("pageInfo") or {}).get("hasNextPage"):
                continue
            got[n["databaseId"]] = [{"id": c["databaseId"], "name": c["name"], "conclusion": "failure"}
                                    for c in cr.get("nodes") or []]
    return got


def progress(args, line):
    path = p(args, "cache", "collect-progress.log")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(time.strftime("%H:%M:%S ") + line + "\n")


def week_slices(since, until, days=7):
    """`since..until` cut into windows of at most `days` days (`YYYY-MM-DD..YYYY-MM-DD`), oldest first."""
    import datetime as dt
    day, last = dt.date.fromisoformat(since), dt.date.fromisoformat(until)
    while day <= last:
        end = min(last, day + dt.timedelta(days=days - 1))
        yield f"{day}..{end}"
        day = end + dt.timedelta(days=1)


RUNS_API_LIMIT = 1000  # the most results the runs API returns for one query; it says nothing of the rest


def list_runs(wf, event, status, window, jq):
    """The output lines of the filter `jq`, applied to each run of one workflow, event and status created in `window`
    (`since..until`, a week_slices window). A window that reaches RUNS_API_LIMIT is listed again in two halves, down to
    one day; a single day that reaches it is reported. The runs are counted before `jq`, which may drop some: each page
    starts with a line `# <runs>`, so no line of `jq` may start with `# `."""
    import datetime as dt
    out = gh("-X", "GET", f"repos/{REPO}/actions/workflows/{wf}/runs", "-f", f"event={event}", "-f", f"status={status}",
             "-f", f"created={window}", "-f", "per_page=100", "--paginate",
             "--jq", f'"# \\(.workflow_runs | length)", (.workflow_runs[] | {jq})')
    lines = [x for x in out.splitlines() if x.strip()]
    count = sum(int(x[2:]) for x in lines if x.startswith("# "))
    if count >= RUNS_API_LIMIT:
        since, until = window.split("..")
        days = (dt.date.fromisoformat(until) - dt.date.fromisoformat(since)).days + 1
        if days > 1:
            return [x for half in week_slices(since, until, (days + 1) // 2) for x in list_runs(wf, event, status, half, jq)]
        print(f"  ! {wf} {event} {since}: {count} {status} runs listed in one day, the runs API's limit: some may be missing",
              file=sys.stderr)
    return [x for x in lines if not x.startswith("# ")]


def collect_reruns(args, window, ledger):
    """Runs that passed only after a re-run (conclusion success, run_attempt > 1): fetch the failed jobs of
    the earlier attempts. Their runs.jsonl row keeps conclusion "success" = passed on re-run, same commit."""
    for wf in args.workflows:
        for event in args.events:
            runs = [json.loads(x)
                    for week in with_progress(f"list green runs, {wf} {event}, weeks", week_slices(*window.split("..")))
                    for x in list_runs(wf, event, "success", week, "select(.run_attempt > 1) | tojson")]
            runs = add_bases(args, [r for r in runs if not args.branches or r["head_branch"] in args.branches])
            runs = [r for r in runs if not skip_run(args, r)]
            print(f"{wf} {event}: {len(runs)} runs green after a re-run in {window}", file=sys.stderr)
            todo = [r for r in sorted(runs, key=lambda r: r["id"]) if args.force or not (
                r["id"] in ledger or os.path.exists(p(args, "cache", "runs", f"{r['id']}.json")))]
            fetch_runs(args, todo, lambda r: [
                (f"attempt {a}", f"repos/{REPO}/actions/runs/{r['id']}/attempts/{a}/jobs?per_page=100", a)
                for a in range(1, r["run_attempt"])],
                lambda r, got, errors, retry=False: progress(
                    args, f"{r['created_at'][:10]} {wf} {run_branch(r)} rerun {r['id']} (attempt {r['run_attempt']}): "
                          f"{got} logs, {errors} errors" + (", retry later" if retry else "")))


def fetch_runs(args, runs, job_lists, done, skip_unlisted=False):
    """Fetch the failed jobs' logs of `runs` (in this order). `job_lists(r)` gives the [(label, jobs, attempt)] of a run:
    `jobs` is a jobs endpoint, or the jobs already listed (failed_jobs_graphql); `attempt` the run attempt they belong to
    (None: no log zip). Two or more failed logs of one attempt come from its log zip in one call (zip_logs), a single
    one from `jobs/<id>/logs`. Up to args.jobs gh calls at a time (job lists and logs), a few runs ahead; but the results
    are written in run order, logs in job order, and save_run last per run, so an interrupted collect leaves complete
    runs in cache/runs/ and resumes after them. `done(r, got, errors, retry=False)` writes the progress line of a run
    (retry: the run is not saved, the next collect fetches it again). A run with a job list or log that failed for a passing
    reason (GhRetryable: rate limit, 5xx) is not saved, so the next collect tries it again; skip_unlisted: neither is
    one whose jobs could not be listed for any reason."""
    from concurrent.futures import ThreadPoolExecutor
    pool = ThreadPoolExecutor(max_workers=max(1, args.jobs))

    def jobs_of(path):
        return [json.loads(x) for x in gh(path, "--paginate", "--jq", ".jobs[] | tojson").splitlines() if x.strip()]

    def plan(r):  # in a worker: list the jobs, queue their logs; returns at once (never waits on another task)
        out = []
        for label, src, attempt in job_lists(r):
            try:
                jobs = jobs_of(src) if isinstance(src, str) else src
            except RuntimeError as e:  # e.g. a jobs endpoint answering 502 on every retry: skip it
                out.append((label, e, []))
                continue
            todo = [j for j in jobs if j.get("conclusion") == "failure" and (args.refresh or not log_file(args, j["id"]))]
            if len(todo) >= 2 and attempt:
                fut = pool.submit(zip_logs, r["id"], attempt, todo)
                out.append((label, None, [(j, fut) for j in todo]))
            else:
                out.append((label, None, [(j, pool.submit(gh, f"repos/{REPO}/actions/jobs/{j['id']}/logs")) for j in todo]))
        return out

    window, ahead = [], max(2, 2 * args.jobs)
    logs_got = failed = 0
    st = RunStep("fetch the logs of runs", len(runs)).__enter__()
    try:
        for i, r in enumerate(runs):
            st.done, st.note = i, f"{logs_got} logs, {failed} errors"
            while len(window) <= i + ahead and len(window) < len(runs):
                window.append(pool.submit(plan, runs[len(window)]))
            got, errors, listed_err, retry = 0, 0, False, False
            for label, err, logs in window[i].result():
                if err:
                    listed_err = True
                    retry |= isinstance(err, GhRetryable)
                    print(f"  ! run {r['id']} {label}: jobs not listed, skipped: {scrub(str(err))[:200]}", file=sys.stderr)
                    progress(args, f"error run {r['id']} {label}: {scrub(str(err))[:200]}")
                    errors += 1
                    continue
                for j, fut in logs:
                    try:
                        log = fut.result()
                        if isinstance(log, dict):  # zip_logs: the logs of the whole attempt
                            log = log[j["id"]]
                            if isinstance(log, RuntimeError):
                                raise log
                    except RuntimeError as e:  # logs expired / proxy blocked / quota
                        retry |= isinstance(e, GhRetryable)
                        print(f"  ! job {j['id']}: {scrub(str(e))[:300]}", file=sys.stderr)
                        progress(args, f"error job {j['id']}: {scrub(str(e))[:200]}")
                        errors += 1
                        continue
                    save_job(args, r["id"], j["id"], j["name"], log, full=True)
                    got += 1
            window[i] = None  # free the logs
            logs_got, failed = logs_got + got, failed + errors
            if retry or (skip_unlisted and listed_err):
                if retry:
                    done(r, got, errors, retry=True)
                continue
            save_run(args, r)  # last: marks the run as fetched
            done(r, got, errors)
    finally:
        st.__exit__()
        pool.shutdown(wait=False, cancel_futures=True)


ALLRUN_FIELDS = ("run_id", "workflow", "event", "branch", "sha", "created_at", "conclusion", "run_attempt")
# + "base" (PR base branch) on pull_request rows only


def load_allruns(args):
    path = p(args, "allruns.jsonl")
    if not os.path.exists(path):
        return {}
    return {r["run_id"]: r for r in (json.loads(l) for l in open(path, encoding="utf-8") if l.strip())}


def with_listing(fields, listed):
    """A run's fields (RUN_FIELDS, of a record or a runs.jsonl row) completed from `listed`, its allruns.jsonl row.
    A value the fields do not know takes the listing's; a pull_request branch stored bare (collected before
    2026-12-02, when run_branch added the head owner) takes the listing's `<owner>:<branch>`, so that runs.jsonl and
    allruns.jsonl name the same workflow/branch pair. Never the other way: a bare listing leaves an owner label."""
    if not listed:
        return fields
    out = dict(fields)
    for k, v in (("branch", listed.get("branch")), ("workflow", listed.get("workflow")),
                 ("event", listed.get("event")), ("sha", listed.get("sha")),
                 ("date", (listed.get("created_at") or "")[:10]), ("base", listed.get("base")),
                 ("project", listed.get("project"))):
        if v and out.get(k) in UNKNOWN_RUN_VALUES:
            out[k] = v
    head = listed.get("branch") or ""
    if (out.get("event") == listed.get("event") == "pull_request" and ":" not in (out.get("branch") or ":")
            and head.split(":", 1)[-1] == out["branch"] and ":" in head):
        out["branch"] = head
    return out


def collect_all_runs(args):
    """Every completed run of the window, green ones included (no logs) -> allruns.jsonl.
    Listed 7 days at a time, less when a week reaches the runs API's limit (list_runs)."""
    rows = load_allruns(args)
    slices = [(week, wf, event) for week in week_slices(args.since, args.until) for wf in args.workflows for event in args.events]
    for week, wf, event in with_progress("list all runs, week and workflow", slices):
        lines = list_runs(wf, event, "completed", week,
                          "{run_id: .id, workflow: .path, event, branch: .head_branch, sha: .head_sha[0:10], created_at,"
                          " conclusion, run_attempt, head_owner: .head_repository.owner.login} | tojson")
        n = 0
        for r in add_bases(args, [json.loads(x) for x in lines]):
            if skip_run(args, r):
                continue
            r["branch"] = run_branch(r)
            r["workflow"] = os.path.basename(r["workflow"] or wf)
            rows[r["run_id"]] = {k: r.get(k) for k in ALLRUN_FIELDS}
            if r.get("base"):
                rows[r["run_id"]]["base"] = r["base"]
            n += 1
        progress(args, f"all-runs {week} {wf} {event}: {n} runs")
    with open(p(args, "allruns.jsonl"), "w", encoding="utf-8") as f:
        for rid in sorted(rows):
            f.write(json.dumps(rows[rid], sort_keys=True) + "\n")
    print(f"all-runs: {len(rows)} runs in allruns.jsonl", file=sys.stderr)


def failed_runs(args, wf, event, window):
    """Failed runs of one workflow and event created in `window` (`since..until`), branch filters applied. Listed 7 days
    at a time, less when a week reaches the runs API's limit (list_runs)."""
    found = {}
    for week in with_progress(f"list failed runs, {wf} {event}, weeks", week_slices(*window.split(".."))):
        found.update((r["id"], r) for r in map(json.loads, list_runs(wf, event, "failure", week, "tojson")))
    runs = list(found.values())
    if args.branches:
        runs = [r for r in runs if r["head_branch"] in args.branches]
    return [r for r in add_bases(args, runs) if not skip_run(args, r)]


# ---- GitLab (scan.json "gitlab"): the listing gives every pipeline with its failed jobs, so one collect reads the failed
# pipelines and the green ones that hide a failed attempt.
_GITLAB = {}  # "client": the one client of this process; (repo, events, forks): (since, runs) already listed


def gitlab_client():
    import gitlab_source
    if "client" not in _GITLAB:
        _GITLAB["client"] = gitlab_source.Client(GITLAB["host"], float(GITLAB.get("delay") or 0.5))
    return _GITLAB["client"]


def gitlab_runs(scan, since, until):
    """The finished pipelines created from `since` to `until`, oldest first (gitlab_source.run_of), `scan.json`
    out_of_scope_branches left out. Listed once per process."""
    import gitlab_source
    events = scan.get("events") or GITLAB_EVENTS
    key = (REPO, tuple(events), bool(GITLAB.get("forks")))
    if key not in _GITLAB or _GITLAB[key][0] > since:
        def step(label, items):
            with RunStep(label) as st:
                for x in items:
                    st.done += 1
                    yield x
        _GITLAB[key] = since, gitlab_source.list_runs(gitlab_client(), REPO, events, since, key[2], step)
    skip = scan.get("out_of_scope_branches") or []
    return [r for _, r in sorted(_GITLAB[key][1].items())
            if since <= r["created_at"][:10] <= until and not out_of_scope(skip, r["branch"], r.get("base"))]


def gitlab_test_jobs(scan, run):
    """The failed test jobs of a pipeline, attempts included: name matched by scan.json `test_jobs` and not by
    `skip_jobs`, and not allowed to fail (a job allowed to fail is watched by nobody, and says nothing of the pipeline)."""
    keep, skip = re.compile(scan.get("test_jobs") or ""), re.compile(scan.get("skip_jobs") or r"(?!)")
    return [j for j in run["failed_jobs"] if keep.search(j["name"]) and not skip.search(j["name"]) and not j["allow_failure"]]


def gitlab_passed(run, jobs):
    """The ids of `jobs` (failed attempts) whose last attempt passed. A job name with no failed last attempt may still
    have been canceled or be running: the pipeline's successful jobs are read to tell."""
    open_ = {j["name"] for j in jobs} - {j["name"] for j in jobs if not j["retried"]}
    if not open_:
        return []
    ok = {j["name"] for j in gitlab_client().jobs(run.get("project") or REPO, run["id"], "SUCCESS") if not j["retried"]}
    return sorted(j["id"] for j in jobs if j["name"] in open_ & ok)


def collect_gitlab(args):
    """Every finished pipeline of the window with a failed test job: the job's JUnit report -> cache/, save_run last. A
    pipeline is read when it is new, or when its `updated_at` changed since (a job retried later); a job already in
    runs.jsonl or in cache/ is not downloaded again. A pipeline with a call that failed for a passing reason is not
    saved, so the next collect tries it again. A refusal stops the scan."""
    from concurrent.futures import ThreadPoolExecutor

    import gitlab_source
    scan, ledger = jload(p(args, "scan.json"), {}) or {}, load_ledger(args)
    runs = [r for r in gitlab_runs(scan, args.since, args.until)
            if not args.branches or r["branch"] in args.branches or r.get("base") in args.branches]
    todo = []
    for r in runs:
        jobs = gitlab_test_jobs(scan, r)
        seen = jload(p(args, "cache", "runs", f"{r['id']}.json")) or ledger.get(r["id"]) or {}
        if jobs and (args.force or args.refresh or seen.get("updated_at") != r["updated_at"]):
            todo.append((r, jobs))
    print(f"{len(runs)} finished pipelines in {args.since}..{args.until}, {len(todo)} to read", file=sys.stderr)

    def job(r, j):
        known = (ledger.get(r["id"]) or {}).get("failed_job_ids") or []
        if not args.refresh and (log_file(args, j["id"]) or j["id"] in known and not args.force):
            return False
        save_job(args, r["id"], j["id"], j["name"], gitlab_client().report(j["report"]) if j["report"] else "", full=True,
                 fmt="junit")
        return True

    pool, got_all, failed = ThreadPoolExecutor(max_workers=max(1, args.jobs)), 0, 0
    try:
        with RunStep("fetch the reports of pipelines", len(todo)) as st:
            ahead, window = 2 * max(1, args.jobs), []
            for i, (r, jobs) in enumerate(todo):
                st.done, st.note = i, f"{got_all} reports, {failed} errors"
                while len(window) <= i + ahead and len(window) < len(todo):
                    r_, jobs_ = todo[len(window)]
                    window.append((pool.submit(gitlab_passed, r_, jobs_), [(j, pool.submit(job, r_, j)) for j in jobs_]))
                passed, reports = window[i]
                got, errors, retry = 0, 0, False
                for what, fut in [(f"run {r['id']}", passed)] + [(f"job {j['id']}", f) for j, f in reports]:
                    try:
                        res = fut.result()
                        got += res is True
                    except gitlab_source.Refused as e:
                        progress(args, f"error {what}: {scrub(str(e))[:200]}")
                        raise
                    except RuntimeError as e:
                        retry |= isinstance(e, gitlab_source.Retryable) or fut is passed
                        print(f"  ! {what}: {scrub(str(e))[:300]}", file=sys.stderr)
                        progress(args, f"error {what}: {scrub(str(e))[:200]}")
                        errors += 1
                window[i] = None
                got_all, failed = got_all + got, failed + errors
                if not retry:
                    save_run(args, {**r, "passed_on_retry_job_ids": passed.result()})
                progress(args, f"{r['created_at'][:10]} {r['workflow']} {r['branch']} run {r['id']}: {got} reports, "
                               f"{errors} errors" + (", retry later" if retry else ""))
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    print(f"{len(todo)} pipelines read, {got_all} reports, {failed} errors", file=sys.stderr)


def collect_all_gitlab(args):
    """collect_all_runs for a GitLab source. `run_attempt` 2: a green pipeline with a failed attempt of a test job."""
    scan, rows = jload(p(args, "scan.json"), {}) or {}, load_allruns(args)
    for r in gitlab_runs(scan, args.since, args.until):
        rows[r["id"]] = {"run_id": r["id"], **{k: r[k] for k in ("workflow", "event", "branch", "sha", "created_at", "conclusion")},
                         "run_attempt": 2 if r["conclusion"] == "success" and gitlab_test_jobs(scan, r) else 1,
                         **{k: r[k] for k in ("base", "project") if r.get(k)}}
    with open(p(args, "allruns.jsonl"), "w", encoding="utf-8") as f:
        for rid in sorted(rows):
            f.write(json.dumps(rows[rid], sort_keys=True) + "\n")
    print(f"all-runs: {len(rows)} runs in allruns.jsonl", file=sys.stderr)


def cmd_collect(args):
    if on_gitlab():
        if args.all_runs:
            return collect_all_gitlab(args)
        if args.reruns:
            print("collect --reruns: nothing to do on GitLab, `collect` reads the retried jobs too", file=sys.stderr)
            return None
        return collect_gitlab(args)
    window = f"{args.since}..{args.until}"
    ledger = load_ledger(args)
    if args.all_runs:
        return collect_all_runs(args)
    if args.reruns:
        return collect_reruns(args, window, ledger)
    for wf in args.workflows:
        for event in args.events:
            runs = failed_runs(args, wf, event, window)
            print(f"{wf} {event}: {len(runs)} failed runs in {window}", file=sys.stderr)
            todo = [r for r in sorted(runs, key=lambda r: r["id"])
                    if (args.force or r["id"] not in ledger)  # already processed (runs.jsonl)
                    # fetched by an interrupted earlier collect; `parse` adds it to runs.jsonl
                    and (args.refresh or not os.path.exists(p(args, "cache", "runs", f"{r['id']}.json")))]
            listed = failed_jobs_graphql(todo)
            if todo:
                print(f"{wf} {event}: failed jobs of {len(listed)} of {len(todo)} runs listed over GraphQL", file=sys.stderr)
            fetch_runs(args, todo, lambda r: [(wf, listed.get(r["id"]) if r["id"] in listed else
                                               f"repos/{REPO}/actions/runs/{r['id']}/jobs?filter=latest&per_page=100",
                                               r.get("run_attempt"))],
                       lambda r, got, errors, retry=False: progress(
                           args, f"{r['created_at'][:10]} {wf} {run_branch(r)} run {r['id']}: {got} logs, {errors} errors"
                                 + (", retry later" if retry else "")),
                       skip_unlisted=True)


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
    comps, component, quiet = [], None, set()  # quiet: lines that set no component (most lines; memoized)
    for line in lines:
        if line in quiet:
            comps.append(component)
            continue
        m = re.match(r"^Testing (src[\\/]\S+)", line) or re.search(r"Configuration: .*?(src[\\/][\w\\/]+?)[\\/]phpunit", line)
        if m:
            component = m.group(1).replace("\\", "/")
        m2 = PNPM_GROUP.match(line)
        if m2:
            component = m2.group(1).rstrip("/")
        if not m and not m2:
            quiet.add(line)
        comps.append(component)
    return comps


def parse_phpunit(lines, comps, opts):
    """PHPUnit result sections, fatals, `An error occurred inside PHPUnit.`, simple-phpunit `Timeout src/…`."""
    out, section = [], None
    quiet = set()  # lines that match none of the patterns below: nothing to do whatever the state (memoized)
    for i, line in enumerate(lines):
        if line in quiet:
            continue
        component = comps[i]
        if PNPM_GROUP.match(line):
            continue
        s = SECTION.match(line)
        if s:
            section = re.sub(r"s$", "", s.group(1)).replace("risky test", "risky")
            continue
        m = numbered = NUMBERED.match(line)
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
            if HTTP_STATUS.match(detail):
                detail = f"{detail} {last_request_exception(lines, i + 1)}".strip()
            if COMMAND_FAILED.match(detail):
                detail = failed_command(lines, i + 1, detail)
            if t:
                key = f"{t['cls']}::{t['meth']}"
                ds = DATA_SET.match(subject, t.end()) if opts.get("data_set_in_key") and not dp else None
                if ds:
                    key += "@" + next(g for g in ds.groups() if g is not None)
                kind = test_kind(section, detail)
            else:  # e.g. "1) /path/vendor/x.php:96" deprecation sources, a .phpt file, a test class
                key = re.sub(r"^.*?/vendor/", "vendor/", subject.replace("\\", "/"))
                key = re.sub(r"^.*?/src/Symfony/", "src/Symfony/", key)
                kind = subject_kind(key, section, detail[:200])
            out.append((i, {"key": key, "kind": kind, "section": section,
                            "excerpt": detail[:200], "component": component}))
            continue
        m = FATAL.search(line) if "Fatal error:" in line else None  # the regex needs it; `in` costs far less than the search
        if m and not line.startswith("PHP Fatal"):
            msg = re.sub(r" in [A-Z]:\\\S+| in /\S+", "", m.group(1)).strip()
            src = re.search(r"src[\\/]Symfony[\\/][\w\\/]+\.php", m.group(1))
            key = "FATAL " + (src.group(0).replace("\\", "/") if src else msg[:80])
            out.append((i, {"key": key, "kind": "fatal", "section": "fatal",
                            "excerpt": msg[:200], "component": component}))
            continue
        phpunit_error = line.strip() == "An error occurred inside PHPUnit."
        m = None if phpunit_error else TIMEOUT_COMPONENT.match(line)
        # an INFRA line is owned by parse_infra; searched only here, where it would become a record, as INFRA is costly
        if (phpunit_error or m) and INFRA.search(line):
            continue
        if phpunit_error:
            msg = next((x.strip() for x in lines[i + 1:i + 4] if x.startswith("Message:")), "Message: ?")
            obj = next((re.search(r"Object\(([\w\\]+Test)\)", x) for x in lines[i + 1:i + 40]
                        if re.search(r"Object\(([\w\\]+Test)\)", x)), None)
            meth = next((re.search(r"build(?:DataProviderTestSuite)?\(.*?'(test\w*)", x) for x in lines[i + 1:i + 40]
                         if re.search(r"build(?:DataProviderTestSuite)?\(.*?'(test\w*)", x)), None)
            key = "PHPUNIT-ERROR " + (obj.group(1) if obj else "?") + (f"::{meth.group(1)}" if meth else "")
            out.append((i, {"key": key, "kind": "phpunit-error", "section": "phpunit-error",
                            "excerpt": msg[:200], "component": component}))
            continue
        if m:
            comp = m.group(1).replace("\\", "/")
            out.append((i, {"key": f"TIMEOUT {comp}", "kind": "timeout", "section": "timeout",
                            "excerpt": line[:200], "component": comp}))
        elif not numbered:  # a numbered line may count once a section starts: never quiet
            quiet.add(line)
    return out


def collision_method(desc):
    """Method name behind a Collision test description, and whether the description was cut by the terminal width.
    Collision drops a leading `test`, puts a space before each capital and lower-cases the rest; a data set follows
    as ` with data set …`. A cut name ends with `…` and keeps it: `testShouldRefuseAnOrderWith…`."""
    cut = desc.find(COLLISION_DATA_SET)
    truncated = False
    if cut >= 0:
        desc = desc[:cut]
    elif desc.endswith("…"):
        desc = desc[:-1]
        n = next((n for n in range(len(COLLISION_DATA_SET), 1, -1) if desc.endswith(COLLISION_DATA_SET[:n])), 0)
        desc = desc[:len(desc) - n] if n else desc
        truncated = n < len(" with d")  # a shorter tail (" with") may also be the method's own words
    meth = "test" + "".join(w[:1].upper() + w[1:] for w in desc.split())
    return meth + ("…" if truncated else "")


def parse_collision(lines, comps, opts):
    """`php artisan test` output. The listing names every failed test in full (`⨯ <description>` under
    `FAIL <class>`); the `FAILED` blocks printed after it, in the same order, carry the message but cut
    `<class> > <description>` to the terminal width. Each block is paired with the next listed test it can name."""
    listed, blocks, cls = [], [], None
    for i, line in enumerate(lines):
        m = COLLISION_CLASS.match(line)
        if m:
            cls = m.group(1)
            continue
        m = COLLISION_TEST.match(line)
        if m and cls:
            listed.append((cls, m.group(1)))
            continue
        m = COLLISION_BLOCK.match(line)
        if m:
            blocks.append((i, m.group(1), m.group(2)))
    out, k = [], 0
    for i, subject, exc in blocks:
        head = subject.rstrip("…").rstrip()

        def names(test):  # both sides may be cut: compare what the two have in common
            full = f"{test[0]} > {test[1]}".rstrip("…").rstrip()
            n = min(len(full), len(head))
            return full[:n] == head[:n]
        j = next((j for j in range(k, len(listed)) if names(listed[j])), None)
        if j is None:
            continue
        (cls, desc), k = listed[j], j + 1
        if any(cls.startswith(px) for px in opts.get("ignore_key_prefixes", [])):
            continue
        detail = next((x.strip() for x in lines[i + 1:i + 4] if x.strip()), "")
        if HTTP_STATUS.match(detail):
            detail = f"{detail} {last_request_exception(lines, i + 1)}".strip()
        elif exc:  # PHPUnit prints the exception class before the message; Collision only has its short name
            detail = f"{exc}: {detail}"
        out.append((i, {"key": f"{cls}::{collision_method(desc)}", "kind": "test",
                        "section": "error" if exc else "failure", "excerpt": detail[:200], "component": comps[i]}))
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


def parse_failed_step(lines, comps, opts):
    """The CI step a job died in, matched against scan.json `failed_step.rules`: [step command prefix, message
    regex or "", kind, key label], first match wins. Kind `setup` (key `STEP <label>`) is the branch's own code,
    kind `infra` (key `INFRA <label>`) the CI environment."""
    rules = opts.get("rules") or []
    end = next((i for i, l in enumerate(lines) if "##[error]Process completed with exit code" in l),
               next((i for i, l in enumerate(lines) if l.startswith("##[error]")), None))
    if end is None or not rules:
        return []
    start = next((i for i in range(end, -1, -1) if lines[i].startswith("##[group]Run ")), None)
    cmd = lines[start][len("##[group]Run "):].strip() if start is not None else ""
    body = lines[next((i for i in range(start or 0, end) if lines[i].startswith("##[endgroup]")), start or 0) + 1:end + 1]
    for prefix, pattern, kind, label in rules:
        if kind not in ("setup", "infra"):
            raise SystemExit(f"scan.json parser: failed_step rule kind {kind!r} (setup or infra)")
        hit = next((l for l in body if re.search(pattern, l)), None) if pattern else None
        if cmd.startswith(prefix) and (hit or not pattern):
            break
    else:
        return []
    fatal = next((m.group(0) for m in map(FATAL.search, body) if m), None)
    box = next((i for i, l in enumerate(body) if re.match(r"In \S+ line \d+:$", l.strip())), None)
    if hit or fatal:
        excerpt = hit or fatal
    elif box is not None:  # artisan prints the exception in a box, hard-wrapped mid-word
        msg = []
        for l in body[box + 1:]:
            if l.strip():
                msg.append(l.strip())
            elif msg:
                break
        excerpt = f"{body[box].strip()} {''.join(msg)}"
    else:
        excerpt = next((l for l in body if re.search(r"\berror\b", l, re.I)), " | ".join(l.strip() for l in body if l.strip()))
    return [(end, {"key": f"{'INFRA' if kind == 'infra' else 'STEP'} {label or prefix}", "kind": kind, "section": kind,
                   "excerpt": scrub(excerpt.replace("##[error]", "").strip())[:200], "component": comps[end]})]


def parse_infra(lines, comps, opts):
    """CI infrastructure (INFRA_KEYS + scan.json infra): kind `infra`, one record per key."""
    out, quiet = [], set()
    for i, line in enumerate(lines):
        if line in quiet:
            continue
        if not INFRA.search(line) or SECTION.match(line):
            quiet.add(line)
            continue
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
    "collision": (parse_collision, ("ignore_key_prefixes",)),
    "playwright": (parse_playwright, ()),
    "vitest": (parse_vitest, ()),
    "step": (parse_step, ()),
    "failed_step": (parse_failed_step, ("rules",)),
    "infra": (parse_infra, ("infra",)),
    "ci_error": (parse_ci_error, ()),
}
DEFAULT_PARSERS = ("phpunit", "infra")  # "ci_error" is also on when the legacy `ci_errors` is true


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
    """Return list of failure dicts found in one job log (order of appearance), and its cleaned lines."""
    return parse_lines([clean(l) for l in text.splitlines()])


def parse_lines(lines):
    """parse_log on lines already cleaned (log_lines reads them from the cache as a stream)."""
    comps = track_components(lines)
    names = enabled_parsers()
    pairs = []
    for rank, name in enumerate(n for n in names if n != "ci_error"):
        pairs += [(i, rank, r) for i, r in PARSERS[name][0](lines, comps, parser_opts(name))]
    found = merge_records(pairs)
    if not found and "ci_error" in names:
        found = [r for _, r in parse_ci_error(lines, comps, parser_opts("ci_error"))]
    return found, lines


HTTP_STATUS = re.compile(r"Expected response status code \[\d+\] but received \d+\.")


def last_request_exception(lines, start, limit=12):
    """Laravel prints the exception behind an unexpected HTTP status after the assertion; without it every 500
    shares one signature. Returns its first line without the file path, or "" when absent."""
    for k in range(start, min(len(lines), start + limit)):
        if k > start and (NUMBERED.match(lines[k]) or SECTION.match(lines[k])):
            return ""
        if lines[k].strip() == "The following exception occurred during the last request:":
            msg = next((x.strip() for x in lines[k + 1:k + 4] if x.strip()), "")
            return re.sub(r" in /\S+$", "", msg)
    return ""


COMMAND_FAILED = re.compile(r"(?:[\w\\]+\\)?ProcessFailedException: The command .*failed\.$")
COMMAND_EXIT = re.compile(r"^Exit Code: \d+ ?\((.+)\)$")
COMMAND_ERROR = re.compile(r"(?:PHP )?(?:Fatal|Parse) error: |\bUncaught \S|^(?:[\w\\]+\\)?\w*(?:Exception|Error)(?: \[[\w-]+\])?: \S"
                           r"|^(?:ERROR|Error): \S|^Could not open input file")


def failed_command(lines, start, detail, limit=600):
    """`detail` (Symfony Process: `ProcessFailedException: The command "…" failed.`) with what the command said first:
    its first error line, after the meaning of its exit code unless that is `General error`. Every failure of one
    command shares one signature without it. The command comes last, where a cut excerpt loses it."""
    code, error, dump = "", "", False
    for k in range(start, min(len(lines), start + limit)):
        if k > start and (NUMBERED.match(lines[k]) or SECTION.match(lines[k])):
            break
        m = None if dump else COMMAND_EXIT.match(lines[k].strip())
        if m:
            code, dump = "" if m.group(1) == "General error" else m.group(1), True
        elif dump and COMMAND_ERROR.search(lines[k].strip()):
            error = re.sub(r" in (?:/|[A-Za-z]:\\).*$", "", lines[k].strip())
            break
    said = ": ".join(x for x in (code, error) if x)
    name, _, command = detail.partition(": ")
    return f"{name.split(chr(92))[-1]}: {said} - {command}" if said else detail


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


def resolve_cut_names(args, recs, old):
    """A test name cut by the terminal width (ends with `…`, see collision_method) gets its full method name when
    exactly one method of the test file starts with it. With `--repo` the file is read in the clone, at the failing
    commit, else on the PR's base branch, else on scan.json `base_branch`; otherwise the name the previous parse
    found for the same job is kept, so `all` gives the same output with or without `--repo`."""
    repo, files = getattr(args, "repo", None), {}
    scan = jload(p(args, "scan.json"), {}) or {}
    before = {}
    for r in old:
        before.setdefault(r["job_id"], []).append(r["key"])

    def methods(rev, path):
        if (rev, path) not in files:
            r = subprocess.run(["git", "-C", repo, "show", f"{rev}:{path}"], capture_output=True, text=True)
            files[rev, path] = re.findall(r"function\s+(\w+)\s*\(", r.stdout) if r.returncode == 0 else None
        return files[rev, path]
    for r in recs:
        if not r["key"].endswith("…"):
            continue
        cut, found = r["key"][:-1], []
        if repo and test_path(r["key"]):
            revs = [r.get("sha"), r.get("base") and f"origin/{r['base']}",
                    scan.get("base_branch") and f"origin/{scan['base_branch']}"]
            known = next((m for m in (methods(rev, test_path(r["key"])) for rev in revs if rev and rev != "?")
                          if m is not None), [])
            found = [f"{cut.split('::', 1)[0]}::{m}" for m in known if m.startswith(cut.split("::", 1)[1])]
        if len(found) != 1:
            found = [k for k in before.get(r["job_id"], []) if k.startswith(cut) and not k.endswith("…")]
        if len(set(found)) == 1:
            r["key"] = found[0]


XML_FORBIDDEN = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")  # a test may print them; XML has no way to hold them


def junit_excerpt(el, own):
    """The line of a JUnit <failure> or <error> that says what went wrong: the first one that is neither the test's own
    name (`own`) nor a line of a JavaScript stack; an error with no message is told apart by where it was thrown."""
    lines = [clean(l).strip() for l in (el.text or "").splitlines()]
    stack = next((l for l in lines if re.match(r"at \S", l)), "")
    said = next((l for l in lines if l and l != own and not re.match(r"at \S", l)), "")
    said = said or clean((el.get("message") or "").strip().split("\n")[0]).strip()
    if stack and (not said or re.fullmatch(r"\w*Error:?", said)):
        said = f"{said} {stack}".strip()
    return said or el.get("type") or el.tag


def parse_junit(text):
    """(records, readable) of a JUnit report: one record per <failure> or <error> of a <testcase>, keyed `Class::method` as
    parse_phpunit does (`data_set_in_key`, `ignore_key_prefixes`), or `<class>::<name>` for another runner. `component`:
    the test's file, without parser `report_root`. A report may hold several XML documents, one per process. A failure
    whose message matches an infrastructure rule (INFRA_KEYS + scan.json infra) is no test's: one `infra` record per key,
    however many tests the outage failed."""
    import xml.etree.ElementTree as ET
    opts, out, readable = parser_opts("phpunit"), [], True
    for doc in re.split(r"(?=<\?xml )", text):
        if not doc.strip():
            continue
        try:
            root = ET.fromstring(XML_FORBIDDEN.sub("", doc.strip()).encode("utf-8", errors="replace"))
        except ET.ParseError:  # a process killed while it wrote its report
            readable = False
            continue
        for tc in root.iter("testcase"):
            cls, name = tc.get("class") or tc.get("classname") or "?", tc.get("name") or "?"
            if any(cls.startswith(px) for px in opts.get("ignore_key_prefixes", [])):
                continue
            own, key = f"{cls}::{name}", f"{cls}::{name}"[:300]
            m = re.match(r"\w+", name) if "\\" in cls else None
            if m:
                ds = DATA_SET.match(name, m.end()) if opts.get("data_set_in_key") else None
                key = f"{cls}::{m.group(0)}" + (f"@{next(g for g in ds.groups() if g is not None)}" if ds else "")
            file = re.sub(CFG["report_root"], "", tc.get("file") or "") if CFG.get("report_root") else tc.get("file")
            for el in tc:
                if el.tag not in ("failure", "error"):
                    continue
                said = junit_excerpt(el, own)
                rec = {"key": key, "kind": "test", "section": el.tag, "excerpt": said[:200], "component": file or None}
                if INFRA.search(said):
                    rec = {"key": next(k for pat, k in INFRA_KEYS if re.search(pat, said)), "kind": "infra", "section": "infra",
                           "excerpt": scrub(said)[:200], "component": None}
                    if any(x["key"] == rec["key"] for x in out):
                        continue
                out.append(rec)
    return out, readable


def job_records(args, job):
    """The records one cached job log gives, before the run fields are added: parse_lines, else one UNATTRIBUTED
    record (from the log's last lines), each key + kind once. Depends only on the log, the job meta, the scan.json
    parser block and the code parser_source_key covers: what the parse cache (parse_cache_key) keeps."""
    if job.get("format") == "junit":
        text = read_log(args, job["id"])
        failures, readable = parse_junit(text)
        failures = failures[:CFG.get("report_max_failures")]
        if not failures:
            failures = [{"key": f"UNATTRIBUTED {short_job(job['name'])}", "kind": "unattributed", "section":
                         "no JUnit report" if not text.strip() else "no failed test in the JUnit report" if readable
                         else "JUnit report not readable", "excerpt": "", "component": None}]
        lines = []
    else:
        failures, lines = parse_lines(log_lines(args, job["id"]))
    if not failures:
        end = next((k for k, l in enumerate(lines) if "Process completed with exit code" in l), len(lines))
        tail = [l for l in lines[:end] if l.strip() and not l.startswith("##[")][-3:]
        reason = "log head truncated" if job.get("truncated") else "no numbered failure in log"
        hint = next((l for l in reversed(lines) if re.search(r"Remaining (direct|indirect) deprecation|Unsilenced", l)), "")
        failures = [{"key": f"UNATTRIBUTED {short_job(job['name'])}", "kind": "unattributed", "section": reason,
                     "excerpt": (hint or " | ".join(tail))[:200], "component": None}]
    out, seen = [], set()
    for f_ in failures:
        ident = (f_["key"], f_["kind"])
        if ident in seen:  # PHPUnit repeats the same deprecation N times per job
            continue
        seen.add(ident)
        f_.pop("raw", None)  # cmd_parse drops it too
        out.append(f_)
    return out


def root_name(x):
    """The name an attribute or subscript chain starts from (`X` for `X.a[0].b`), else None."""
    import ast
    while isinstance(x, (ast.Attribute, ast.Subscript)):
        x = x.value
    return x.id if isinstance(x, ast.Name) else None


def parser_source_key(src):
    """sha1 of the code job_records runs, from this script's source `src`: the top-level functions, classes and
    assignments it reaches by name, transitively; every top-level function, and the __main__ guard, that writes a
    reached global X (`global X`, X at the root of a stored or deleted target, `X[a].b = `, `del X[0]`, or of any
    method call, `X.m(...)`: apply_parser_config; in the guard, module scope, also `X = ` and `del X`), CFG aside:
    cmd_parse hashes its value; and every top-level statement that is not a def, a class, an assignment, an import,
    the docstring or the __main__ guard. Each one is hashed as its ast.dump (a comment does not change the key, a
    decorator or a Python upgrade does), sorted, so moving code does not change the key; any other edit (collect,
    classify, report...) leaves it alone. Limit: a write through an alias (`k = INFRA_KEYS; k.pop()` in an unreached
    function or in the guard) is not seen."""
    import ast
    import hashlib
    tree = ast.parse(src)
    defs, writers, always = {}, {}, []
    for k, node in enumerate(tree.body):
        guard = (isinstance(node, ast.If) and isinstance(node.test, ast.Compare)
                 and isinstance(node.test.left, ast.Name) and node.test.left.id == "__name__")
        if guard or isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if not guard:
                defs.setdefault(node.name, []).append(node)
            for x in ast.walk(node):
                names = x.names if isinstance(x, ast.Global) else []
                if isinstance(x, (ast.Attribute, ast.Subscript)) and isinstance(x.ctx, (ast.Store, ast.Del)):
                    names = [root_name(x)]
                elif isinstance(x, ast.Call) and isinstance(x.func, ast.Attribute):
                    names = [root_name(x.func)]
                elif guard and isinstance(x, ast.Name) and isinstance(x.ctx, (ast.Store, ast.Del)):
                    names = [x.id]
                for name in names:
                    if name:
                        writers.setdefault(name, []).append(node)
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            for t in node.targets if isinstance(node, ast.Assign) else [node.target]:
                for x in ast.walk(t):
                    if isinstance(x, ast.Name):
                        defs.setdefault(x.id, []).append(node)
        elif not (isinstance(node, (ast.Import, ast.ImportFrom))
                  or k == 0 and isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)):
            always.append(node)  # e.g. INFRA_KEYS.append(...) between two assignments
    nodes = {id(n): n for n in always}
    seen, todo = set(), ["job_records"] + [x.id for n in always for x in ast.walk(n) if isinstance(x, ast.Name)]
    while todo:
        name = todo.pop()
        if name in seen or name not in defs:
            continue
        seen.add(name)
        for node in defs[name] + (writers.get(name, []) if name != "CFG" else []):  # CFG's value is in the key
            if id(node) not in nodes:
                nodes[id(node)] = node
                todo += [x.id for x in ast.walk(node) if isinstance(x, ast.Name)]
    h = hashlib.sha1()
    for seg in sorted(ast.dump(n) for n in nodes.values()):  # decorators in, comments and blank lines out
        h.update(seg.encode() + b"\0")
    return h.hexdigest()


def parse_cache_key(args, job_id, code_key):
    """sha1 of what job_records reads: `code_key` (parser_source_key + the scan.json parser block), the job meta and the
    cached log's bytes. The parse cache, cache/parse/<job>.json, is reused only under the same key."""
    import hashlib
    h = hashlib.sha1(code_key.encode())
    for path in (p(args, "cache", "jobs", f"{job_id}.json"), log_file(args, job_id)):
        h.update(b"\0" + (os.path.basename(path).encode() if path else b"-") + b"\0")
        if path:
            with open(path, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
    return h.hexdigest()


def cmd_parse(args):
    """--strict (also rebuild-check --from-cache): a cached full log is the only source of its job's records.
    Incremental: a job whose parse_cache_key is unchanged takes its records from cache/parse/ (git-ignored) instead of
    re-reading its log; --full re-reads every log. The output is the same either way."""
    import hashlib
    strict = getattr(args, "strict", False)
    use_cache = getattr(args, "parse_cache", True)  # rebuild-check --from-cache: neither read nor write it
    reuse = use_cache and not getattr(args, "full", False)
    with open(os.path.abspath(__file__), encoding="utf-8") as f:
        code_key = hashlib.sha1((parser_source_key(f.read()) + json.dumps(CFG, sort_keys=True)).encode()).hexdigest()
    out, cached_jobs, tails, reparsed = [], set(), set(), 0
    ledger = load_ledger(args)
    for meta_path in with_progress("parse: job logs", sorted(glob.glob(p(args, "cache", "jobs", "*.json")))):
        job = jload(meta_path)
        cached_jobs.add(job["id"])
        if job.get("truncated"):
            tails.add(job["id"])
        run = jload(p(args, "cache", "runs", f"{job['run_id']}.json"), {}) or {}
        if not run.get("branch") and job["run_id"] in ledger:
            # A log fetched by hand (save_job only) has no cache/runs file: take the run from runs.jsonl,
            # or every record of that job would be rewritten with branch "?" and no date.
            row = ledger[job["run_id"]]
            run = {**{k: row.get(k) for k in ("branch", "workflow", "event", "sha", "base", "project") if row.get(k)},
                   "created_at": row.get("date") or "", **{k: v for k, v in run.items() if v}}
        base = {"run_id": job["run_id"], "job_id": job["id"], "job": short_job(job["name"]),
                "branch": run.get("branch", "?"), "workflow": run.get("workflow", "?"),
                "event": run.get("event", "?"), "sha": run.get("sha", "?"),
                "date": (run.get("created_at") or "")[:10]}
        base.update({k: run[k] for k in ("base", "project") if run.get(k)})
        key = parse_cache_key(args, job["id"], code_key) if use_cache else None
        hit = jload(p(args, "cache", "parse", f"{job['id']}.json")) if reuse else None
        if hit and hit.get("key") == key:
            recs = hit["records"]
        else:
            recs = job_records(args, job)
            reparsed += 1
            if use_cache:
                jdump(p(args, "cache", "parse", f"{job['id']}.json"), {"key": key, "records": recs})
        out += [{**base, **f_} for f_ in recs]
    if use_cache:  # entries of jobs no longer in cache/jobs
        for path in glob.glob(p(args, "cache", "parse", "*.json")):
            if not os.path.basename(path)[:-5].isdigit() or int(os.path.basename(path)[:-5]) not in cached_jobs:
                os.remove(path)
    # records of jobs whose log is not in this cache (older scans, other agents) are kept, and so are the
    # attributed records of a cached job that now parses as UNATTRIBUTED only (a shorter, tail-only log);
    # strict keeps the latter only where the job's metadata says the cached log is a tail
    old = load_failures(args)
    resolve_cut_names(args, out, old)
    if old:
        new_kinds = {}
        for r in out:
            new_kinds.setdefault(r["job_id"], set()).add(r["kind"])
        out += [r for r in old if r["job_id"] not in cached_jobs
                or (new_kinds.get(r["job_id"]) == {"unattributed"} and r["kind"] != "unattributed"
                    and (not strict or r["job_id"] in tails))]
    # a job with attributed records (e.g. found later by `resolve`) drops its UNATTRIBUTED record
    attributed = {r["job_id"] for r in out if r["kind"] != "unattributed"}
    out = [r for r in out if r["kind"] != "unattributed" or r["job_id"] not in attributed]
    listing = load_allruns(args)
    for r in out:
        r["sig"] = sig_of(r["kind"], r.get("excerpt", ""))
        r.pop("raw", None)  # the matched log line; dropped 2026-12-03 (unused, 8 of pr's 47 MB)
        r.update(with_listing({k: r[k] for k in RUN_FIELDS if k in r}, listing.get(r["run_id"])))
    out.sort(key=lambda r: (r["key"], r["sig"], r["run_id"], r["job_id"]))
    write_ledger(args, out, strict, listing)
    write_failures(args, out)
    args.reparsed = reparsed
    print(f"{len(out)} failure records ({len(cached_jobs)} jobs in cache, {reparsed} parsed, "
          f"{len(cached_jobs) - reparsed} from cache/parse)", file=sys.stderr)


def write_ledger(args, recs, strict=False, listing=None):
    """runs.jsonl: one line per processed run (a run with at least one parsed job log). strict: rows and job ids
    come from the cache and the records only; the previous file still fills the fields of a run that is not cached.
    `listing` (allruns.jsonl rows by run id) completes each row's run fields (with_listing), as parse does its records."""
    ledger = load_ledger(args)
    listing = listing or {}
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
    for rid in sorted(set(runs) | (set() if strict else set(ledger))):
        old = ledger.get(rid, {})
        kept = {} if strict else old
        cached = jload(p(args, "cache", "runs", f"{rid}.json"), {}) or {}
        rec = first.get(rid, {})
        e = runs.get(rid, {"failed": set(), "parsed": set(), "unattributed": set()})
        pr_base_ = cached.get("base") or old.get("base") or rec.get("base")
        fields = with_listing({
            **({"base": pr_base_} if pr_base_ else {}),
            "workflow": cached.get("workflow") or old.get("workflow") or rec.get("workflow", "?"),
            "event": cached.get("event") or old.get("event") or rec.get("event", "?"),
            "branch": cached.get("branch") or old.get("branch") or rec.get("branch", "?"),
            "sha": cached.get("sha") or old.get("sha") or rec.get("sha", "?"),
            "date": (cached.get("created_at") or "")[:10] or old.get("date") or rec.get("date", "?"),
            **{k: v for k in GITLAB_ROW_FIELDS if (v := cached.get(k) or old.get(k))},
        }, listing.get(rid))
        rows.append({
            **fields,
            "run_id": rid,
            "conclusion": cached.get("conclusion") or old.get("conclusion") or "failure",
            "failed_job_ids": sorted(e["failed"] | set(kept.get("failed_job_ids", []))),
            "parsed_job_ids": sorted(e["parsed"] | set(kept.get("parsed_job_ids", []))),
            "unattributed_job_ids": sorted((e["unattributed"] | set(kept.get("unattributed_job_ids", [])))
                                           - (e["parsed"] - e["unattributed"])),
        })
    with open(p(args, "runs.jsonl"), "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------- classify
BROKEN_RUN_MAX_ENTRIES = 200  # scan.json broken_run_max_entries when the key is absent; 0 turns the filter off


def entry_id(r):
    """The backlog id (`key#sig`) of a failures.jsonl record."""
    return f"{r['key']}#{r.get('sig') or sig_of(r['kind'], r.get('excerpt', ''))}"


def broken_runs(recs, limit, maintained):
    """{run_id: distinct entries} of the runs broken as a whole (scan.json broken_run_max_entries; 0 = off): more than
    `limit` distinct entries (key#sig, every kind) failed in the run, and its own branch (own_head) does not match
    `maintained`, a compiled regex: a break on a maintained branch stays in the backlog. classify leaves the records of
    these runs out of the backlog; failures.jsonl keeps them."""
    if not limit:
        return {}
    ids, branch = {}, {}
    for r in recs:
        ids.setdefault(r["run_id"], set()).add(entry_id(r))
        branch[r["run_id"]] = r.get("branch") or ""
    return {rid: len(s) for rid, s in sorted(ids.items())
            if len(s) > limit and not maintained.search(own_head(branch[rid]) or "")}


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
      - >= 2 failures outside a series, on different commits, >= `recurrence_min_hours` / 24 UTC days apart
        (48 h: the first and the last two calendar days apart or more, e.g. Monday and Wednesday), and at least
        one of them on a maintained branch or on >= `recurrence_min_branches` distinct branches (default 4, 0 = off):
        two PR branches that each broke the test are not a flake; such an entry falls through to mass_reason / unknown.
    A *series* (`o["_series"]` = its length, set by cmd_classify from allruns.jsonl) is the same key#sig failing
    in the same job on >= `series_min_runs` consecutive runs of a branch with no green run in between:
    a branch breakage, never flaky evidence. A failure the same UTC day, the day before or the day after a series
    of the same key#sig on another branch belongs to it (upmerge). Days come from committed dates, never cache/. A non-maintained branch (feature / PR branch, see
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
    if kind == "breakage":
        return "real", "known breakage of the environment (scan.json known_breakages)"
    if kind == "deprecation":
        return "real", "deprecation"
    if kind == "notice":
        return "real", NOTICE_REASON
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
    # a pass on the same commit outweighs an error text that looks like a code break (an environment's missing class)
    if any(o.get("_rerun") for o in occ):
        return "flaky", "passed on re-run (same commit)"
    for pat, why in REAL_PATTERNS:
        if re.search(pat, text, re.I):
            return "real", why
    in_series = [o.get("_t", 0) for o in occ if o.get("_series")]
    # the same breakage reaches the other branches through upmerges: an isolated failure the same day, the day
    # before or the day after a series of the same key#sig (any branch) belongs to that breakage
    free = [o for o in occ if not o.get("_series")
            and not any(abs(o.get("_t", 0) - t) <= 86400 for t in in_series)]
    if not free:
        return "real", f"branch breakage: fails in {max(o['_series'] for o in occ)} consecutive runs"
    maintained = re.compile(rules.get("maintained_branches_regex") or DEFAULT_MAINTAINED)
    ident = lambda o: o["sha"] if maintained.search(o.get("branch") or "") else ("branch", o.get("branch"))
    per_sha = {}
    for o in free:  # `_attempt`, `_passed_too`: GitLab only (RunContext)
        per_sha.setdefault(o["sha"], set()).update([] if o.get("_passed_too") else [o.get("_attempt") or o["job_id"]])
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
        days = round((times[-1] - times[0]) / 86400)
        if days * 24 >= (rules.get("recurrence_min_hours") or 48):
            min_br = rules.get("recurrence_min_branches")
            min_br = 4 if min_br is None else min_br
            if (not min_br or len(branches) >= min_br
                    or any(maintained.search(o.get("branch") or "") for o in free)):
                return "flaky", f"fails intermittently on {len(ids)} unrelated commits over {days} days"
            return ("real", mass) if mass else (
                "unknown", f"fails on {len(ids)} commits over {days} days, only on feature/PR branches "
                           f"({len(branches)} branches, fewer than {min_br}): breakage or flake?")
        return ("real", mass) if mass else (
            "unknown", f"fails on {len(ids)} commits within {days} day{'' if days == 1 else 's'} (breakage or flake?)")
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
    """Read-only git queries on a clone, cached; None when a commit or a branch is unknown to the clone."""
    def __init__(self, repo):
        self.repo, self.cache = repo, {}

    def _out(self, *argv):
        if argv not in self.cache:
            r = subprocess.run(["git", "-C", self.repo, *argv], capture_output=True, text=True)
            self.cache[argv] = r.stdout if r.returncode == 0 else None
        return self.cache[argv]

    def is_ancestor(self, a, b):
        if (a, b) not in self.cache:
            r = subprocess.run(["git", "-C", self.repo, "merge-base", "--is-ancestor", a, b], capture_output=True)
            self.cache[(a, b)] = {0: True, 1: False}.get(r.returncode)
        return self.cache[(a, b)]

    def branch_ref(self, name):
        """The first of upstream/<name>, origin/<name>, <name> the clone knows."""
        return next((ref for ref in (f"upstream/{name}", f"origin/{name}", name)
                     if self._out("rev-parse", "--verify", "--quiet", ref + "^{commit}") is not None), None)

    def merge_base(self, a, b):
        out = self._out("merge-base", a, b)
        return out.strip() if out else None

    def fork_point(self, ref, sha):
        """(base, merge): the merge-base of `sha` and the branch `ref`, and None; when `ref` already holds `sha`, the
        merge-base with `ref` just before the merge commit that brought `sha` in (a binary search of the first-parent
        history), and that merge. (None, None) when there is none: `sha` is itself on the first-parent history."""
        if not self.is_ancestor(sha, ref):
            return self.merge_base(ref, sha), None
        line = (self._out("rev-list", "--first-parent", ref) or "").split()  # newest first
        lo, hi = 0, len(line)  # line[lo] holds sha, line[hi] does not
        while hi - lo > 1:
            mid = (lo + hi) // 2
            lo, hi = (mid, hi) if self.is_ancestor(sha, line[mid]) else (lo, mid)
        if hi == len(line) or line[lo].startswith(sha):
            return None, None
        return self.merge_base(line[hi], sha), line[lo]

    def changed_files(self, a, b):
        out = self._out("diff", "--name-only", a, b)
        return None if out is None else set(out.splitlines())


def after_merge(created, merged_at):
    """Is a run created at `created` (ISO, or a bare date) later than `merged_at` (ISO, or a bare date)? With a bare date
    on either side only a later day counts: a run of the merge day may predate the merge."""
    if len(merged_at) <= 10 or created.endswith("T00:00:00Z") or len(created) <= 10:
        return created[:10] > merged_at[:10]
    return created[:19] > merged_at[:19]


def fix_check(entry, git, prev_check, base_branch="", created=None):
    """Compare each occurrence with fixed_by.commits {branch: sha}.
    open_branches: occurrences on a branch below every fix branch (the fix never reaches it).
    regressed: occurrences whose commit already contains the fix (needs --repo; kept from the
    previous run otherwise, so `all` without --repo stays deterministic).
    No commit recorded but fixed_by.merged_at set: regressed = push runs on scan.json `base_branch` created after the
    merge (`created`: run id -> allruns.jsonl created_at, else the occurrence's date), with or without --repo."""
    fb = entry.get("fixed_by") or {}
    commits = fb.get("commits") or {}
    if not commits:
        if not (fb.get("merged_at") and base_branch):
            return {}
        created = created or {}
        runs = sorted({o["run_id"] for o in entry["occurrences"] if o.get("branch") == base_branch and not o.get("base")
                       and after_merge(created.get(o["run_id"]) or o.get("date") or "", fb["merged_at"])})
        return {"open_branches": [], "regressed_runs": runs} if runs else {}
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


SUGGEST_RULES = ("T", "D")


def suggest_scope(e, maintained):
    """Does the entry get suggested verdicts: status new, class unknown (override included), kind test, every failure
    on one branch that `maintained` (compiled maintained_branches_regex) does not match?"""
    branches = {o.get("branch") or "" for o in e["occurrences"]}
    return ((e.get("status") or "new") == "new" and (e.get("classification_override") or e["classification"]) == "unknown"
            and e["kind"] == "test" and len(branches) == 1 and not maintained.search(next(iter(branches))))


def suggest_t(e, git, base_branch, maintained):
    """Rule T, "the branch changes this test file": for every failure, `git diff --name-only` from the merge-base of its
    base and its commit (for a merged branch, the base just before the merge: Git.fork_point) lists the test's file.
    The base is the PR's when it is a maintained branch, else scan.json `base_branch`, else the PR's whatever it is.
    {rule, evidence, verified (the commits checked)} when it holds; None when it does not or cannot be checked."""
    tp = test_file(e)
    if not tp or not git:
        return None
    seen = {}
    for o in sorted(e["occurrences"], key=lambda o: (o["sha"], o.get("base") or "")):
        base = o.get("base")
        if base_branch and not (base and maintained.search(base)):
            base = base_branch  # a step PR into a project branch counts the project's changes too
        if not base:
            return None
        if (o["sha"], base) in seen:
            continue
        ref = git.branch_ref(base)
        mb, merge = git.fork_point(ref, o["sha"]) if ref else (None, None)
        files = git.changed_files(mb, o["sha"]) if mb else None
        if not files or not any(f == tp or f.endswith("/" + tp) for f in files):
            return None
        seen[(o["sha"], base)] = f"merge-base {mb[:10]} with {base}" + (f" before its merge {merge[:10]}" if merge else "")
    return {"rule": "T", "evidence": f"{tp} changed by every failing commit since its merge-base: " + ", ".join(
                f"{sha} ({how})" for (sha, _), how in seen.items()),
            "verified": sorted({sha for sha, _ in seen})}


def suggest_d(occurrences, patterns):
    """Rule D, "deterministic code error": every failure's excerpt matches one of `patterns` ([regex, label]).
    {rule, evidence} or None."""
    hits = {}
    for o in occurrences:
        hit = next(((label, m.group(0)) for pat, label in patterns
                    for m in [re.search(pat, o.get("excerpt") or "")] if m), None)
        if not hit:
            return None
        hits.setdefault(hit[0], hit[1])
    return {"rule": "D", "evidence": "engine error in every failure: " + "; ".join(
        f"{label} (`{text[:80]}`)" for label, text in sorted(hits.items()))} if hits else None


def suggestions(e, git, stored, base_branch, patterns, maintained):
    """(shown, kept): the suggested verdicts of an entry, rules T then D, and rule T's result to keep in manual.json
    `suggested`. T is computed with a clone only, again when a failure's commit is not among its verified ones;
    without a clone the stored result is kept and shown when it covers every failure. D is computed every time."""
    if not suggest_scope(e, maintained):
        return [], None
    shas = {o["sha"] for o in e["occurrences"]}
    covered = lambda t: bool(t) and shas <= set(t.get("verified") or [])
    kept = stored if covered(stored) or not git else suggest_t(e, git, base_branch, maintained)
    shown = [{"rule": "T", "evidence": kept["evidence"]}] if covered(kept) else []
    d = suggest_d(e["occurrences"], patterns)
    return shown + ([d] if d else []), kept or None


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
    _rerun  - the run passed after a re-run (runs.jsonl conclusion "success"), or the job did (GitLab, passed_ids);
    _attempt, _passed_too - GitLab only: what counts as one job of a commit (two attempts of a job are one), and whether
              the same commit has a pipeline of this variant with no failed test job: a commit runs in many pipelines there;
    _series - length of the run of consecutive failures of this key#sig in this job on this branch
              (0 if shorter than `series_min_runs`), from allruns.jsonl (green runs included);
    _t      - the run's UTC day (epoch of its midnight), from allruns.jsonl created_at else the runs.jsonl date, for
              the upmerge and recurrence rules; the series order keeps created_at.
    `neutral`: runs that tell nothing about a key (broken_runs): never a pass that breaks a series."""

    def __init__(self, args, recs, scan, neutral=()):
        import datetime as dt
        self.min_runs = CFG.get("series_min_runs") or 3
        self.neutral = set(neutral)
        ledger = load_ledger(args)
        allruns = load_allruns(args)
        self.green_after_rerun = {rid for rid, r in ledger.items() if r.get("conclusion") == "success"}
        self.passed = passed_ids(ledger)
        self.passed_variants = {(r.get("sha"), r.get("workflow")) for rid, r in allruns.items()
                                if r.get("conclusion") == "success" and rid not in ledger} if on_gitlab() else set()
        self.unsure_jobs = {}  # run_id -> job names stopped by a non-test failure (fatal, timeout, unattributed...)
        for r in recs:
            if r["kind"] not in ("test", "notice"):  # a notice does not stop the job's tests
                self.unsure_jobs.setdefault(r["run_id"], set()).add(r["job"])
        # committed dates only (never cache/): allruns.jsonl created_at, else the runs.jsonl date
        self.created = {}
        for rid, r in allruns.items():
            self.created[rid] = r.get("created_at") or ""
        for rid in ledger:
            self.created.setdefault(rid, (ledger[rid].get("date") or "") + "T00:00:00Z")
        self.epoch = {}  # the run's UTC day, as the epoch of its midnight
        for rid, c in self.created.items():
            try:
                self.epoch[rid] = dt.datetime.strptime(c[:10], "%Y-%m-%d").replace(tzinfo=dt.timezone.utc).timestamp()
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
        self.missing = {}  # (workflow, branch) with no allruns.jsonl row -> its occurrences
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
        non-test failure, or a failed run whose logs were not fetched, is neutral. job None (series_any_job): every
        job of the run must have stopped on test failures only."""
        key = (pair, job)
        if key not in self._ok:
            pre, n = [0], 0
            for rid in self.seq[pair]:
                concl = (self.allruns.get(rid) or self.ledger.get(rid) or {}).get("conclusion")
                passed = concl == "success" and rid not in self.green_after_rerun or (
                    rid in self.ledger and concl != "success" and (
                        not self.unsure_jobs.get(rid) if job is None else job not in self.unsure_jobs.get(rid, set())))
                n += 1 if passed and rid not in self.neutral else 0
                pre.append(n)
            self._ok[key] = pre
        return self._ok[key]

    def annotate(self, occurrences, sig=None):
        out = [dict(o) for o in occurrences]
        groups = {}
        for o in out:
            o["_mass"] = self.mass.get((o["job_id"], sig), (0, 0))
            o["_rerun"] = passed_on_rerun(o, self.passed)
            if on_gitlab():
                o["_attempt"] = (o["run_id"], o.get("job"))
                o["_passed_too"] = (o.get("sha"), o.get("workflow")) in self.passed_variants
            o["_t"] = self.epoch.get(o["run_id"], 0)
            o["_series"] = 0
            job = None if CFG.get("series_any_job") else o.get("job")
            groups.setdefault(((o.get("workflow"), o.get("branch")), job), []).append(o)
        for (pair, job), os_ in groups.items():
            if pair not in self.seq:
                self.missing.setdefault(pair, []).extend(os_)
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
    skip = set(INHERIT_FIELDS) if e.get("inherited_from") else set()
    m = {f: e[f] for f in MANUAL_KEYS if f in e and f not in skip and e[f] != MANUAL_KEY_DEFAULTS.get(f, "")}
    regressed = (e.get("fix_check") or {}).get("regressed_runs")
    if regressed and (e.get("fixed_by") or {}).get("commits"):  # date-fallback runs are recomputed by every classify
        m["regressed_runs"] = regressed
    if e.get("suggest_check"):
        m["suggested"] = e["suggest_check"]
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


def known_breakages(recs, scan, passed):
    """The records with the ones scan.json `known_breakages` explains given its key: [{"job": regex, "branch": regex of the
    whole target branch (the run's own when it has none), "label"}]. Only a job that names no test and that no attempt
    passed; failures.jsonl keeps the record as parsed, so a rule removed gives the job back."""
    rules = scan.get("known_breakages") or []
    out = []
    for r in recs:
        hit = next((b for b in rules if r["kind"] == "unattributed" and not passed_on_rerun(r, passed)
                    and re.search(b["job"], r["job"]) and re.fullmatch(b["branch"], r.get("base") or r.get("branch") or "")), None)
        out.append({**r, "key": f"BREAKAGE {hit['label']}", "kind": "breakage", "sig": sig_of("breakage", "")} if hit else r)
    return out


def cmd_classify(args):
    """failures.jsonl + manual.json -> out/backlog.json (+ manual.json: regressed status). No previous backlog is read."""
    recs = load_failures(args)
    manual = jload(p(args, "manual.json"), {}) or {}
    git = Git(args.repo) if getattr(args, "repo", None) else None
    scan = jload(p(args, "scan.json"), {}) or {}
    if scan.get("known_breakages"):
        recs = known_breakages(recs, scan, passed_ids(load_ledger(args)))
    if scan.get("maintained_branches") and not CFG.get("maintained_branches_regex"):
        CFG["maintained_branches_regex"] = "^(" + "|".join(re.escape(b) for b in scan["maintained_branches"]) + ")$"
    maintained = re.compile(CFG.get("maintained_branches_regex") or DEFAULT_MAINTAINED)
    limit = int(scan.get("broken_run_max_entries", BROKEN_RUN_MAX_ENTRIES) or 0)
    broken = broken_runs(recs, limit, maintained)
    groups, left_out = {}, set()
    for r in recs:
        if r["run_id"] in broken:
            left_out.add(entry_id(r))
        else:
            groups.setdefault(entry_id(r), []).append(r)
    left_out -= set(groups)  # entries that failed in broken runs only
    ctx = RunContext(args, recs, scan, neutral=broken)
    listed = {rid: r.get("created_at") or "" for rid, r in load_allruns(args).items()}  # not ctx.created: no cache/
    sib = sibling_dir(args)
    sib_manual = (jload(os.path.join(sib, "manual.json"), {}) or {}) if sib else {}
    patterns = SUGGEST_REAL_PATTERNS + [tuple(x) for x in scan.get("suggest_real_patterns") or []]
    backlog = {}
    for eid in with_progress("classify: entries", sorted(groups)):
        occ = groups[eid]
        m = manual.get(eid, {})
        merged = {}
        for o in occ:
            merged[(o["run_id"], o["job_id"])] = {k: o[k] for k in
                ("run_id", "job_id", "job", "branch", "workflow", "event", "sha", "date", "excerpt", "base", "project") if k in o}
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
        if m.get("links_searched"):
            entry["links_searched"] = m["links_searched"]
        for f in MANUAL_FIELDS:
            entry[f] = m.get(f, MANUAL_DEFAULTS.get(f, ""))
        if sib and not has_decision(m) and has_decision(sib_manual.get(eid, {})):
            for f in INHERIT_FIELDS:
                entry[f] = sib_manual[eid].get(f, MANUAL_DEFAULTS.get(f, ""))
            entry["inherited_from"] = os.path.basename(sib)
        entry["fix_check"] = fix_check(entry, git, {"regressed_runs": m.get("regressed_runs", [])},
                                       scan.get("base_branch") or "", listed)
        if entry["fix_check"].get("regressed_runs"):
            entry["status"] = "regressed"
        shown, kept = suggestions(entry, git, m.get("suggested"), scan.get("base_branch") or "", patterns, maintained)
        if shown:
            entry["suggested"] = shown
        if kept:
            entry["suggest_check"] = kept
        backlog[eid] = entry
    orphans = sorted(set(manual) - set(backlog) - left_out)
    if orphans:
        print(f"warning: {len(orphans)} manual.json ids have no failures.jsonl record (kept in manual.json): "
              f"{', '.join(orphans[:5])}", file=sys.stderr)
    keep = getattr(args, "keep_inputs", False)
    if not keep:
        save_manual(args, backlog)
    jdump(outp(args, "backlog.json"), backlog)
    runs = {}
    for r in recs:
        if r["run_id"] in broken:
            runs.setdefault(r["run_id"], {"run_id": r["run_id"], "branch": r.get("branch") or "", "event": r.get("event") or "",
                                          "date": r.get("date") or "", "entries": broken[r["run_id"]]})
    jdump(outp(args, "broken_runs.json"), {"limit": limit, "entries_left_out": len(left_out),
                                           "records_left_out": sum(r["run_id"] in broken for r in recs),
                                           "runs": [runs[rid] for rid in sorted(runs)]})
    if not keep:  # no STAMP for an unsaved manual.json: the next reader classifies again and saves it
        write_stamp(args)
    c = {}
    for e in backlog.values():
        k = e.get("classification_override") or e.get("classification")
        c[k] = c.get(k, 0) + 1
    print(f"backlog: {len(backlog)} entries {dict(sorted(c.items()))}", file=sys.stderr)
    if broken:
        kept_ = len(left_out & set(manual))
        print(f"broken runs: {len(broken)} runs with more than {limit} entries on a branch that is not maintained "
              f"(scan.json broken_run_max_entries) left out of the backlog: {len(left_out)} entries failed only there"
              + (f", {kept_} of them in manual.json (kept)" if kept_ else "") + " (out/broken_runs.json)", file=sys.stderr)
    warning = missing_pairs_warning(ctx.missing, scan.get("out_of_scope_branches") or [])
    if warning:
        print(warning, file=sys.stderr)


def missing_pairs_warning(missing, skip):
    """The classify warning for workflow/branch pairs with no allruns.jsonl row ((workflow, branch) -> occurrences),
    by cause: runs the listing lacks (the window to list again), or out-of-scope branches, never listed. None if none."""
    if not missing:
        return None
    scoped = {pair: os_ for pair, os_ in missing.items()
              if not all(out_of_scope(skip, o["branch"], o.get("base")) for o in os_)}
    parts = []
    if scoped:
        days = sorted(o["date"][:10] for os_ in scoped.values() for o in os_ if o.get("date"))
        window = f"--since {days[0]} --until {days[-1]}" if days else "over their dates"
        parts.append(f"{len(scoped)} with runs allruns.jsonl does not list (run `collect --all-runs {window}`)")
    if len(missing) > len(scoped):
        parts.append(f"{len(missing) - len(scoped)} on out_of_scope_branches only, which collect --all-runs skips")
    return (f"warning: no allruns.jsonl data for {len(missing)} workflow/branch pairs: series detection off there: "
            + "; ".join(parts))


# ---------------------------------------------------------------- link (search)
def search_terms(entry):
    key = entry["key"]
    # the first Class::method: a data set may itself hold `::` (`m@Foo::BAR (#3)`), and a FATAL or CI-ERROR key is a
    # message that names one anywhere (`FATAL Declaration of A\Mock@anonymous::query(string $sql`) or holds a bare `::`
    m = re.search(r"(?:([\w\\]+)(?:@anonymous|>)?|\?)::(\w+)", key)  # `?::testX`: class unknown; `It<A\B>::current`
    if m:
        return [m.group(2)] + ([m.group(1).rsplit("\\", 1)[-1]] if m.group(1) else [])
    if key.startswith("FATAL "):  # file name + first significant word of the message
        base = key.split(" ", 1)[1].rsplit("/", 1)[-1].replace(".php", "")
        word = next((w for w in re.findall(r"[A-Za-z]{4,}", entry["occurrences"][0]["excerpt"])
                     if w.lower() not in ("class", "fatal", "error", "cannot")), "")
        return [f"{base} {word}".strip()]
    if key.startswith("TIMEOUT "):  # component names are too generic; search CI timeouts (on Windows when only there)
        windows = all("windows" in o.get("workflow", "") for o in entry.get("occurrences", [])) and entry.get("occurrences")
        return [f'"{key.split("/")[-1]}" timeout' + (" windows" if windows else "")]
    return []  # UNATTRIBUTED: nothing to search until the full log is fetched


SEARCH_FLOOR = 2.1  # seconds between two search calls: the authenticated search API allows 30 per minute


class Pacer:
    """Spaces the `search/issues` calls from GitHub's answer to the previous one (`x-ratelimit-remaining` and
    `x-ratelimit-reset`): the time left in the rate-limit window spread over the calls left, never less than `floor`
    seconds; no call left = wait for the reset. The quota is per user, so another process searching with the same token
    slows this one down instead of making it hit the limit. `clock` and `sleep` are replaced by the selftest."""

    def __init__(self, floor=SEARCH_FLOOR, clock=time.time, sleep=time.sleep):
        self.floor, self.clock, self.sleep = floor, clock, sleep
        self.next_at, self.slept = 0.0, 0.0

    def wait(self):
        d = self.next_at - self.clock()
        if d > 0:
            self.sleep(d)
            self.slept += d

    def update(self, headers):
        now, gap = self.clock(), self.floor
        try:
            remaining, reset = int(headers["x-ratelimit-remaining"]), float(headers["x-ratelimit-reset"])
        except (KeyError, TypeError, ValueError):
            remaining = None
        if remaining is not None:
            left = max(0.0, reset - now)
            gap = max(gap, left + 1 if remaining <= 0 else left / remaining)
        self.next_at = now + gap


def gh_search(q, per_page=20):
    """One `search/issues` call -> (items as cached in the search cache, lower-case response headers)."""
    out = gh("-i", "-X", "GET", "search/issues", "-f", f"q={q}", "-f", f"per_page={per_page}")
    head, body = (re.split(r"\r?\n\r?\n", out, maxsplit=1) + [""])[:2]
    headers = {k.strip().lower(): v.strip() for k, _, v in (l.partition(":") for l in head.splitlines()[1:])}
    items = [{"number": it["number"], "title": it["title"], "state": it["state"], "created_at": it["created_at"],
              "pr": it.get("pull_request") is not None} for it in (json.loads(body or "{}").get("items") or [])]
    return items, headers


def search_cache_file(d, q):
    return os.path.join(d, re.sub(r"[^\w.-]+", "_", q) + ".json")


def search_cache_dirs(args):
    """Search cache directories, the shared one first (the only one written): <flaky-scan>/.cache/search/<owner>_<repo>/
    (git-ignored, one per repository, so sibling state dirs of a repository share it), then the older per-dir caches
    <dir>/cache/search/ of this state dir and of the other state dirs of the same repository (read only)."""
    parent = os.path.dirname(os.path.abspath(args.dir))
    shared = os.path.join(parent, ".cache", "search", re.sub(r"[^\w.-]+", "_", REPO))
    own = os.path.abspath(args.dir)
    siblings = sorted(os.path.join(parent, n) for n in os.listdir(parent)
                      if os.path.join(parent, n) != own and os.path.isfile(os.path.join(parent, n, "scan.json"))
                      and ((jload(os.path.join(parent, n, "scan.json"), {}) or {}).get("repo", DEFAULT_REPO) == REPO))
    return [shared] + [os.path.join(d, "cache", "search") for d in [own] + siblings]


def cached_search(dirs, term):
    """Cached items of `repo:<REPO> <term>`, or None. Also reads the older two-query cache (`is:issue` + `is:pull-request`,
    both needed) and copies what it finds into the shared cache (dirs[0])."""
    q = f"repo:{REPO} {term}"
    for d in dirs:
        items = jload(search_cache_file(d, q))
        if items is not None:
            if d != dirs[0]:
                jdump(search_cache_file(dirs[0], q), items)
            return items
    for d in dirs:
        pair = [jload(search_cache_file(d, f"repo:{REPO} {kind} {term}")) for kind in ("is:issue", "is:pull-request")]
        if None not in pair:
            items = pair[0] + pair[1]
            jdump(search_cache_file(dirs[0], q), items)
            return items
    return None


TRACKER_PAGES = 50  # most pages of the tracker's list read by one `link`


def tracker_issues(args, tracker, refresh=False, fetch=None):
    """The issues of scan.json `tracker`, as the search cache holds them: a JSON list read page after page (from 0) until
    one is empty or repeats, `delay` seconds apart, once per UTC day (<flaky-scan>/.cache/search/<repo>/tracker-<day>.json).
    tracker: {"url", "page_param", "items": key of the list, "number", "title", "state", "created" (epoch): keys of an item,
    "closed": values of `state` that mean closed, "delay", "issue": address with {number}}."""
    import datetime as dt

    import gitlab_source
    path = os.path.join(search_cache_dirs(args)[0], f"tracker-{time.strftime('%Y-%m-%d', time.gmtime())}.json")
    found = None if refresh else jload(path)
    if found is not None:
        return found
    fetch = fetch or gitlab_source.Client(host_of(tracker["url"]), float(tracker.get("delay") or 1)).fetch
    found, closed = {}, {str(x) for x in tracker.get("closed") or []}
    for page in with_progress("list the tracker's issues, pages", range(TRACKER_PAGES)):
        try:
            rows = json.loads(fetch(f"{tracker['url']}&{tracker.get('page_param') or 'page'}={page}")).get(tracker["items"]) or []
        except RuntimeError as e:
            if not page or not str(e).endswith("HTTP 404"):
                raise
            rows = []  # past the last page
        new = {int(x[tracker["number"]]): x for x in rows if int(x[tracker["number"]]) not in found}
        if not new:
            break
        for n, x in new.items():
            found[n] = {"number": n, "title": x[tracker["title"]], "pr": False,
                        "state": "closed" if str(x.get(tracker["state"])) in closed else "open",
                        "created_at": dt.datetime.fromtimestamp(int(x.get(tracker["created"]) or 0), dt.timezone.utc).isoformat()}
    else:
        print(f"  ! tracker: {TRACKER_PAGES} pages read and more to come: the list is cut", file=sys.stderr)
    found = [found[n] for n in sorted(found)]
    jdump(path, found)
    return found


def tracker_matches(issues, terms):
    """The issues whose title names the test class (the method when the class is unknown) as a word; `terms`: search_terms."""
    rx = re.compile(r"(?<!\w)" + re.escape(terms[-1]) + r"(?!\w)") if terms else re.compile(r"(?!)")
    return [it for it in issues if rx.search(it["title"])]


def cmd_link(args):
    """Related issues/PRs of the flaky, state-leak and unknown entries (--classes): one search per term (the method
    name; also the class without --quick), issues and PRs together (`pr` comes from the item's pull_request field)."""
    # Skipped: entries with links or a `links_searched` date (unless --refresh), and entries that get no candidate
    # file (single_branch_noise; unless --all-entries).
    scan = jload(p(args, "scan.json"), {}) or {}
    if on_gitlab() and not scan.get("tracker"):
        print("link: scan.json has no `tracker`: nothing to search", file=sys.stderr)
        return
    ensure_out(args)
    backlog = jload(outp(args, "backlog.json"), {})
    items, noise, _ = candidate_items(args, backlog, scan)
    scopes = {}
    for eid, e, scope, occ, meth in items:
        scopes.setdefault(eid, set()).add((eid, scope) in noise)
    todo, skipped = [], 0
    for k, e in sorted(backlog.items()):
        if ((e.get("classification_override") or e.get("classification")) not in args.classes
                or (not args.refresh and (e.get("links") or e.get("links_searched")))
                or (args.match and not re.search(args.match, k))):
            continue
        if not args.all_entries and scopes.get(k) == {True}:  # every candidate scope of the entry is noise
            skipped += 1
            continue
        todo.append(k)
    issues = tracker_issues(args, scan["tracker"], args.refresh) if on_gitlab() and todo and not args.dry_run else []
    dirs = search_cache_dirs(args)
    pacer = Pacer(SEARCH_FLOOR if args.sleep is None else args.sleep)
    today = time.strftime("%Y-%m-%d", time.gmtime())
    calls, hits, planned, fresh = 0, 0, set(), set()  # fresh: terms searched by this run (--refresh: once each)
    print(f"link: {len(todo)} entries to search, {skipped} skipped (no candidate file: candidate_min_branches; "
          f"--all-entries searches them)", file=sys.stderr)
    try:  # an interrupted link keeps the entries it finished (and the cache all its searches)
        for key in with_progress("link: entries", todo):
            links = {}
            terms = search_terms(backlog[key])[:1 if args.quick else 2]
            for term in terms[:1] if on_gitlab() else terms:
                if on_gitlab():  # one list for every entry
                    items_, term = tracker_matches(issues, search_terms(backlog[key])), "tracker"
                else:
                    items_ = None if args.refresh and term not in fresh else cached_search(dirs, term)
                if items_ is None:
                    if args.dry_run:
                        calls += term not in planned
                        planned.add(term)
                        continue
                    pacer.wait()
                    items_, headers = gh_search(f"repo:{REPO} {term}")
                    pacer.update(headers)
                    jdump(search_cache_file(dirs[0], f"repo:{REPO} {term}"), items_)
                    fresh.add(term)
                    calls += 1
                else:
                    hits += 1
                for it in items_:
                    if re.match(r"Release v\d", it["title"]):  # release PRs list every change: noise
                        continue
                    links[it["number"]] = {"number": it["number"], "title": it["title"][:120],
                                           "state": it["state"], "pr": it["pr"], "date": it["created_at"][:10],
                                           "matched": term}
            if args.dry_run or not terms:
                continue
            backlog[key]["links"] = [links[n] for n in sorted(links, reverse=True)][:6]
            backlog[key]["links_searched"] = today
            print(f"{key}: {len(links)} links", file=sys.stderr)
    finally:
        if not args.dry_run:
            jdump(outp(args, "backlog.json"), backlog)
            save_manual(args, backlog)
            write_stamp(args)
    print(f"link: {'would make' if args.dry_run else 'made'} {calls} search calls, {hits} answered from the cache"
          + (f", {pacer.slept:.0f} s paced" if pacer.slept else ""), file=sys.stderr)


# ---------------------------------------------------------------- report
def md(s):
    return (s or "").replace("|", "\\|").replace("\n", " ")


def cmd_report(args):
    ensure_out(args)
    backlog = jload(outp(args, "backlog.json"), {})
    order = {"flaky": 0, "state-leak": 0, "unknown": 1, "infra": 2, "real": 3}
    rows = sorted(backlog.values(), key=lambda e: (
        order.get(e.get("classification_override") or e["classification"], 9),
        -len(e["occurrences"]), e["id"]))
    meta = jload(p(args, "scan.json"), {}) or {}
    out = [f"# Flaky test backlog — {REPO}", "",
           f"Window: {meta.get('since', '?')} → {meta.get('until', '?')} · workflows: "
           f"{'every pipeline' if on_gitlab() else ', '.join(meta.get('workflows', WORKFLOWS))} · events: {', '.join(meta.get('events', ['push']))}",
           "", "Generated by `flaky_scan.py report` from `out/backlog.json` (do not edit this file; set manual fields with `annotate`).",
           "", "| # | test / signature | sig | class | why | occ | branches | jobs | first excerpt | runs | links | status |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for i, e in enumerate(rows, 1):
        occ = e["occurrences"]
        cls = e.get("classification_override") or e["classification"]
        runs = sorted({(o["run_id"], o.get("project") or "") for o in occ})
        fb = e.get("fixed_by") or {}
        fixed = f" (fixed by #{fb['pr']})" if fb.get("pr") else ""
        if (e.get("fix_check") or {}).get("open_branches"):
            fixed += f" — open on {', '.join(e['fix_check']['open_branches'])}"
        out.append("| {} | `{}` | {} | **{}** | {} | {} | {} | {} | {} | {} | {} | {} |".format(
            i, md(e["key"]), e.get("sig", ""), cls, md(e["reason"]), len(occ),
            ", ".join(sorted({o["branch"] for o in occ})),
            md("; ".join(sorted({o["job"] for o in occ}))[:120]),
            md(occ[0]["excerpt"][:110] if occ else "(no occurrence left)"),
            " ".join(f"[{r}]({run_url(r, project)})" for r, project in runs[:4]) + (" …" if len(runs) > 4 else ""),
            " ".join(f"#{l['number']}{'(PR)' if l['pr'] else ''}" for l in e.get("links", [])[:4]) or "—",
            md(e.get("status", "new")) + md(fixed) + (f" — {md(e['notes'])}" if e.get("notes") else ""),
        ))
    with open(outp(args, "BACKLOG.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    print(f"wrote {outp(args, 'BACKLOG.md')} ({len(rows)} rows)", file=sys.stderr)


# ---------------------------------------------------------------- resolve (truncated logs)
GREP = re.compile(r"^\d+\) (?:Symfony\\|[\w\\]+::)|KO src[\\/]|Remaining (direct|self|indirect).*deprecation|Unsilenced deprecation|"
                  r"Legacy deprecation|Other deprecation|Fatal error|Timeout src[\\/]|^(FAILURES|ERRORS)!|^\s*\d+x(: | in )")


def host_of(url):
    from urllib.parse import urlsplit
    try:
        return urlsplit(url).hostname or "?"
    except ValueError:  # not a valid URL (a test's `http://[::1`, a message cut inside the brackets)
        return "?"


def scrub(text):
    """Replace any URL by its host so signed query strings are never printed or stored."""
    return re.sub(r"https?://[^\s\"']+", lambda m: host_of(m.group(0)), text)


def grep_lines(text, limit=40):
    return grep_stream(text.splitlines(), limit)


def grep_stream(raw_lines, limit=40):
    """grep_lines over an iterable of raw lines, one pass with one line of lookahead; stops once `limit` lines are found
    (later ones would be cut anyway)."""
    out, follow = [], False

    def add(b):
        b = scrub(b)[:220]
        if b and b not in out:
            out.append(b)
    for raw in raw_lines:
        l = clean(raw)
        if follow:  # the line after a `<n>x` count line
            add(l.strip())
            follow = False
        if len(out) >= limit:
            break
        if GREP.search(l):
            add(l)
            follow = bool(re.match(r"^\s*\d+x", l))
    return out[:limit]


def fetch_url(url, dest):
    r = subprocess.run(["curl", "-sS", "-L", "--max-time", "180", "-o", dest, "-w", "%{http_code}", url],
                       capture_output=True, text=True)
    return (r.stdout.strip() or "000"), scrub(r.stderr.strip())[:300]


# extract: what triage, fixer and reviewer read of a failed job (failure output and its surroundings, never the whole log)
EXTRACT_DIR = "extracts"  # <state dir>/extracts/<job>.txt, committable: the logs themselves stay in the git-ignored cache/
EXTRACT_LISTED = re.compile(r"^\s+[⨯!]\s")  # Collision listing: a failed or warned test
EXTRACT_BLOCK = re.compile(r"^\s+FAILED\s|^\d+\) [\w\\]+::")  # Collision failure block, PHPUnit numbered failure
EXTRACT_BLOCK_END = re.compile(r"^\s+FAILED\s|^\d+\) [\w\\]+::|^\s*Tests:\s")
EXTRACT_SUMMARY = re.compile(r"^\s*(?:Tests:|Duration:|Time:|ERRORS!|FAILURES!|OK \(|There (?:was|were) \d+ )")
EXTRACT_ERROR = re.compile(r"##\[error\]|Fatal error|Segmentation fault|Premature end of PHP process|KO src[\\/]")
EXTRACT_VERSION = 1  # the header names it: a rule change raises it, and `extract` rewrites the files of an older one


def extract_text(raw_lines, head, before=25, block=60):
    """The extract of one job log: its failing and warned tests with 3 lines before, 1 after and their class header
    (Collision listing), each
    failure block up to `block` lines or the next block (Collision `FAILED`, PHPUnit `N) Class::method`), the summary
    lines, the `before` lines ahead of each `##[error]` / fatal / segfault line and 2 after, the step headers. Kept lines
    are `<line number>: <line>` with their timestamps, colours stripped, URLs cut to their host; `...` marks a gap."""
    raw = [scrub(ANSI.sub("", l)) for l in raw_lines]
    body = [TS.sub("", l) for l in raw]
    keep, header = set(), None

    def add(a, b):
        keep.update(range(max(0, a), min(len(raw), b)))
    for i, l in enumerate(body):
        if COLLISION_CLASS.match(l):
            header = i
        if EXTRACT_LISTED.match(l):
            add(i - 3, i + 2)
            if header is not None:
                add(header, header + 1)
        elif EXTRACT_BLOCK.match(l):
            j = i + 1
            while j < len(body) and j < i + block and not EXTRACT_BLOCK_END.match(body[j]):
                j += 1
            add(i, j)
        elif EXTRACT_SUMMARY.match(l) or l.startswith("##[group]Run "):
            add(i, i + 1)
        if EXTRACT_ERROR.search(l):
            add(i - before, i + 3)
    out, prev = [f"{head} ({len(raw)} lines; extract v{EXTRACT_VERSION})"], -1
    for i in sorted(keep):
        if i != prev + 1:
            out.append("...")
        out.append(f"{i + 1}: {raw[i][:600]}")
        prev = i
    return "\n".join(out) + "\n"


def cmd_extract(args):
    """cache/logs -> <dir>/extracts/<job>.txt (extract_text). A file of the current EXTRACT_VERSION newer than its
    cached log is kept unless --refresh; an older one is rebuilt and rewritten only when its bytes change. The content
    depends on the log alone, so a rebuild gives the same bytes."""
    n = kept = 0
    for meta_path in with_progress("extract: job logs", sorted(glob.glob(p(args, "cache", "jobs", "*.json")))):
        job = jload(meta_path)
        dest = p(args, EXTRACT_DIR, f"{job['id']}.txt")
        if not log_file(args, job["id"]):
            continue
        old = None
        if os.path.exists(dest) and not args.refresh:
            with open(dest, encoding="utf-8") as f:
                old = f.read()
            # the log is read again only when it changed after the extract; the bytes still come from the log alone.
            # Same time = read again: file times move by steps of some ms, so the log may have been replaced since
            if (old.split("\n", 1)[0].endswith(f"extract v{EXTRACT_VERSION})")
                    and os.stat(log_file(args, job["id"])).st_mtime_ns < os.stat(dest).st_mtime_ns):
                kept += 1
                continue
        text = extract_text(raw_log_lines(args, job["id"]),
                            f"# job {job['id']} run {job.get('run_id')} {job.get('name', '')}".rstrip())
        if text == old:
            os.utime(dest)
            kept += 1
            continue
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "w", encoding="utf-8") as f:
            f.write(text)
        n += 1
    print(f"extract: {n} files written to {p(args, EXTRACT_DIR)}, {kept} already there (--refresh rewrites them)",
          file=sys.stderr)


def run_months(args):
    """run id -> YYYY-MM of its creation: allruns.jsonl, else runs.jsonl's date, else cache/runs/<run>.json."""
    months = {rid: (r.get("created_at") or "")[:7] for rid, r in load_allruns(args).items()}
    for rid, r in load_ledger(args).items():
        months.setdefault(rid, (r.get("date") or "")[:7])
    return months


def archive_dest(month, dest_dir):
    """The archive directory, symlinks resolved, or exit: `month` is YYYY-MM and no git work tree holds the directory
    (any repository, not only the state dir's: one `git add` would publish the logs)."""
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month or ""):
        sys.exit(f"archive: month {month!r} is not YYYY-MM")
    dest_dir = os.path.realpath(dest_dir)
    probe = dest_dir
    while not os.path.isdir(probe):
        probe = os.path.dirname(probe)
    top = subprocess.run(["git", "-C", probe, "rev-parse", "--show-toplevel"], capture_output=True,
                         text=True).stdout.strip()
    if top:
        sys.exit(f"archive: {dest_dir} is inside the git work tree {top}: give a directory outside any")
    return dest_dir


def archive_path(args, month, dest_dir):
    return os.path.join(os.path.realpath(dest_dir), f"{os.path.basename(os.path.normpath(args.dir))}-logs-{month}.tar.xz")


def archived_members(path):
    """{member name: bytes} of an existing month archive ({} when there is none), or exit when it is damaged: it is
    never replaced then, since it may hold logs that can no longer be fetched."""
    import lzma
    import tarfile
    if not os.path.exists(path):
        return {}
    try:
        with tarfile.open(path) as old:
            return {m.name: old.extractfile(m).read() for m in old.getmembers() if m.isfile()}
    except (tarfile.TarError, EOFError, lzma.LZMAError, OSError) as e:
        sys.exit(f"archive: {path} is damaged ({e}): repair or move it by hand; it is not replaced")


def archive_logs(args, month, dest_dir):
    """The cached logs (decompressed) and job metas of the jobs whose run was created in `month` -> one
    <dest_dir>/<state dir>-logs-<month>.tar.xz, outside any git work tree. An existing archive of that month is
    merged, never shrunk: a member no longer cached is kept, a cached one replaces its archived copy. Members sorted,
    times and owners zeroed: the same members give the same bytes."""
    import io
    import lzma
    import tarfile
    dest_dir = archive_dest(month, dest_dir)
    months, cached = run_months(args), {}
    for meta_path in with_progress("archive: job logs", sorted(glob.glob(p(args, "cache", "jobs", "*.json")))):
        job = jload(meta_path)
        rid = job.get("run_id")
        if not log_file(args, job["id"]) or months.get(rid, (jload(p(args, "cache", "runs", f"{rid}.json"), {}) or {})
                                                        .get("created_at", "")[:7]) != month:
            continue
        cached[f"jobs/{job['id']}.json"] = open(meta_path, "rb").read()
        cached[f"logs/{job['id']}.log"] = read_log(args, job["id"]).encode("utf-8")
    path = archive_path(args, month, dest_dir)
    if not cached:
        print(f"archive: no cached log of a run created in {month}"
              + (f"; {path} left as it is" if os.path.exists(path) else ""), file=sys.stderr)
        return None
    members = archived_members(path)
    kept = sum(1 for n in members if n.startswith("logs/") and n not in cached)
    members.update(cached)
    order = lambda n: (int(re.sub(r"\D", "", n) or 0), n.startswith("logs/"), n)  # per job: meta, then log
    os.makedirs(dest_dir, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dest_dir, suffix=".tmp")
    try:
        with open(fd, "wb") as raw, lzma.open(raw, "wb", preset=6) as xz, tarfile.open(fileobj=xz, mode="w") as tar:
            for name, data in with_progress("archive: files compressed", sorted(members.items(), key=lambda kv: order(kv[0]))):
                info = tarfile.TarInfo(name)
                info.size, info.mtime, info.mode = len(data), 0, 0o644
                tar.addfile(info, io.BytesIO(data))
    except BaseException:
        os.unlink(tmp)
        raise
    os.replace(tmp, path)
    print(f"archive: {sum(1 for n in members if n.startswith('logs/'))} job logs of {month} ({kept} kept from the "
          f"existing archive, no longer cached) -> {path} ({os.path.getsize(path)} bytes)", file=sys.stderr)
    return path


def ordered_map(fn, items, workers):
    """fn(item) for every item, `workers` calls at a time and at most 2 * workers items ahead (bounded memory); yields the
    results in item order, so the caller writes them as a sequential run would. workers <= 1: plain map."""
    items = list(items)
    if workers <= 1:
        yield from map(fn, items)
        return
    from concurrent.futures import ThreadPoolExecutor
    pool, window = ThreadPoolExecutor(max_workers=workers), []
    try:
        for i in range(len(items)):
            while len(window) < min(len(items), i + 1 + 2 * workers):
                window.append(pool.submit(fn, items[len(window)]))
            yield window[i].result()
            window[i] = None
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def cmd_resolve(args):
    """UNATTRIBUTED jobs: stored tail -> check-run annotations -> full log -> none (--full-logs: full log always)."""
    if on_gitlab():  # a job log needs a token there: never read in number
        print("resolve: nothing to do on GitLab: a job's failures come from its JUnit report. Read the log of one job by "
              "hand (KNOWLEDGE.md \"This analysis\" says with which token).", file=sys.stderr)
        return
    recs = load_failures(args)
    meta_by_job = {r["job_id"]: r for r in recs}
    jobs = sorted({r["job_id"] for r in recs if r["kind"] == "unattributed"} | set(args.jobs or []))
    urls = jload(args.log_urls, {}) if args.log_urls else {}
    todo = [jid for jid in jobs if not out_of_scope(args.skip_branches, meta_by_job.get(jid, {}).get("branch", "?"),
                                                     meta_by_job.get(jid, {}).get("base"))]

    def attempt(jid):
        """Network part of one job (annotations, full log), run in a worker: returns (row, downloaded full log text or
        None, grep of the stored log, reused). A full log already in cache/ (full_log_marked) is reused, and so are the
        annotations in cache/annotations/, unless --refetch: no gh call, and the row a call would give. Writes nothing
        but its own cache/annotations/<job>.json and temporary cache/full/<job>.log."""
        m = meta_by_job.get(jid, {})
        row = {"job_id": jid, "run_id": m.get("run_id"), "branch": m.get("branch", "?"),
               "workflow": m.get("workflow", "?"), "job": m.get("job", "?"),
               "source": "none", "lines": [], "log_host": None, "fetch": None}
        text, reused = None, False
        nonempty = [False]

        def stream():
            for l in raw_log_lines(args, jid):
                nonempty[0] = True
                yield l
        tail = grep_stream(stream())  # the stored log, read once; a full one is also what `cached` stands for
        url = urls.get(str(jid))
        cached = not args.refetch and not (not url and args.no_gh) and nonempty[0] and full_log_marked(args, jid)
        if any(re.match(r"^\d+\) (?:Symfony\\|[\w\\]+::)|.*KO src|.*Fatal error", l) for l in tail):
            row.update(source="tail", lines=tail)
        if row["source"] == "none" and not args.no_gh and not (cached and args.full_logs):  # the full log decides
            try:
                ann_path = p(args, "cache", "annotations", f"{jid}.json")
                ann = None if args.refetch else jload(ann_path)
                if ann is None:  # a finished check-run's annotations no longer change; an error is not cached
                    ann = json.loads(gh(f"repos/{REPO}/check-runs/{jid}/annotations") or "[]")
                    jdump(ann_path, ann)
                msgs = [scrub(f"{a.get('annotation_level')}: {a.get('message', '')}".replace("\n", " "))[:220] for a in ann]
                msgs = [x for x in msgs if not re.search(r"Process completed with exit code|Node\.js \d+", x)]
                if msgs:
                    row.update(source="annotations", lines=msgs)
            except RuntimeError as e:
                row["annotations_error"] = scrub(str(e))[:200]
        if row["source"] == "none" or (args.full_logs and row["source"] in ("tail", "annotations")):
            dest = p(args, "cache", "full", f"{jid}.log")
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            ok = False
            if cached:  # already stored by collect or an earlier resolve: the row a download would give
                reused = True
                row.update(source="full log", lines=tail, log_host=host_of(url) if url else None,
                           fetch="HTTP 200" if url else "gh api ok")
            elif url:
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
                with open(dest, encoding="utf-8", errors="replace") as f:
                    text = f.read()
                row.update(source="full log", lines=grep_lines(text))
            if os.path.exists(dest):
                os.remove(dest)  # a full log is kept gzipped in cache/logs (save_job, below)
        return row, text, tail, reused

    rows, nreused = [], 0
    for row, text, tail, reused in with_progress_of(
            "resolve: jobs", len(todo), ordered_map(attempt, todo, args.parallel)):  # written in job order, as sequential
        nreused += reused
        if text is not None and not reused:  # longest log wins; `all` re-attributes
            save_job(args, row["run_id"] or 0, row["job_id"], meta_by_job.get(row["job_id"], {}).get("job", ""), text,
                     full=True)
        if row["source"] == "none":
            row["lines"] = tail[:3] or ["unattributed (log truncated)"]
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
    print(f"resolve: {len(rows)} jobs {dict(sorted(by.items()))}, {nreused} full logs reused from the cache "
          f"(--refetch downloads them); wrote RESOLVE.md (run `all` next)", file=sys.stderr)


ACCEPT_ALONE = ("status", "override", "notes", "append_notes", "board", "fixed_by", "merged_at", "fix_commit", "all_sigs",
                "cause")


def accept_suggested(args, backlog):
    """`annotate --accept-suggested T|D --owner <who> [--match <regex>]`: every open entry that carries that suggested
    verdict (and whose id the regex matches) takes status not-flaky, override real on a flaky, state-leak or unknown
    class, the owner, and a dated note naming the rule, the confirmer and the evidence. Returns the entries touched."""
    import datetime as dt
    rule, who = args.accept_suggested, args.owner
    if not who:
        sys.exit("--accept-suggested needs --owner <who>: the note names who confirmed the rule")
    extra = [f for f in ACCEPT_ALONE if getattr(args, f, None) not in (None, False, [])]
    if extra:
        sys.exit(f"--accept-suggested takes --owner and --match only, got {', '.join('--' + f.replace('_', '-') for f in extra)}")
    rx = getattr(args, "match_flag", None) or args.match
    day = dt.datetime.now(dt.timezone.utc).date().isoformat()
    hits = []
    for eid in sorted(backlog):
        e = backlog[eid]
        s = next((x for x in e.get("suggested") or [] if x["rule"] == rule), None)
        if not s or e.get("status", "new") not in OPEN_STATUSES or (rx and not re.search(rx, eid)):
            continue
        e["status"], e["owner"] = "not-flaky", who
        if (e.get("classification_override") or e["classification"]) in TEST_CLASSES + ("unknown",):
            e["classification_override"] = "real"
        line = f"{day}: rule {rule} suggested, confirmed by {who}: {s['evidence']}"
        e["notes"] = f"{e['notes']}\n{line}" if e.get("notes") else line
        e.pop("inherited_from", None)
        e.pop("suggested")
        e.pop("suggest_check", None)
        hits.append(eid)
    jdump(outp(args, "backlog.json"), backlog)
    save_manual(args, backlog)
    write_stamp(args)
    print(f"accept-suggested {rule}: {len(hits)} entries set not-flaky (override real)", file=sys.stderr)
    return hits


def cmd_annotate(args):
    ensure_out(args)
    backlog = jload(outp(args, "backlog.json"), {})
    if getattr(args, "accept_suggested", None):
        return accept_suggested(args, backlog)
    if getattr(args, "match_flag", None):
        args.match = args.match_flag
    if args.match is None:
        sys.exit("annotate: give the regex selecting the entry")
    hits = [k for k in sorted(backlog) if re.search(args.match, k)]
    if len(hits) > 1 and args.all_sigs:
        for h in hits:
            sub_args = argparse.Namespace(**{**vars(args), "match": "^" + re.escape(h) + "$", "match_flag": None,
                                             "all_sigs": False})
            cmd_annotate(sub_args)
        return
    if len(hits) != 1:
        sys.exit(f"--match must select exactly one entry, got {len(hits)}: {hits[:5]}")
    if args.fixed_by == "" and (args.merged_at or args.fix_commit):
        sys.exit("--fixed-by '' removes the whole fix record: not with --merged-at or --fix-commit")
    e = backlog[hits[0]]
    was = {f: json.dumps(e.get(f), sort_keys=True) for f in INHERIT_FIELDS}
    if args.status:
        e["status"] = args.status
    if args.owner is not None:
        e["owner"] = args.owner
    if args.override is not None:
        e["classification_override"] = args.override
    elif args.status == "not-flaky" and (e.get("classification_override") or e["classification"]) in TEST_CLASSES + ("unknown",):
        e["classification_override"] = "real"  # the triage's verdict, so status and class agree; --override wins
    if args.notes is not None:
        e["notes"] = args.notes
    if args.append_notes:
        import datetime as dt
        line = f"{dt.datetime.now(dt.timezone.utc).date().isoformat()}: {args.append_notes}"
        e["notes"] = f"{e['notes']}\n{line}" if e.get("notes") else line
    if args.board is not None:
        e["board"] = args.board
    if getattr(args, "cause", None):
        # Checked after --status and --override, so one call can set the verdict and the cause.
        causes = load_causes(args)
        cls = e.get("classification_override") or e["classification"]
        if args.cause not in causes:
            sys.exit(f"--cause {args.cause}: no such slug in {p(args, 'causes.json')} (create it with `cause`)")
        status = e.get("status", "new")
        if is_ci(e) and status != "triaged":
            sys.exit(f"--cause: {hits[0]} is a CI entry (class infra or kind fatal) with status {status}; a CI card takes "
                     "status triaged, e.g. --status triaged")
        if not is_ci(e) and (cls not in TEST_CLASSES or status in ("new", "not-flaky")):
            sys.exit(f"--cause: {hits[0]} has no flaky or state-leak verdict (class {cls}, status {status}); "
                     "set it first, e.g. --status triaged --override flaky")
        cb = causes[args.cause].get("board") or ""
        if e.get("board") and cb and e["board"] != cb:
            sys.exit(f"--cause {args.cause}: the entry's board {e['board']} differs from the cause's board {cb}")
        e["cause"] = args.cause
    elif getattr(args, "cause", None) == "":
        e["cause"] = ""
    if args.status or args.override is not None or args.board is not None or getattr(args, "cause", None) is not None:
        # A verdict leaves the entry with a next action: a triaged flaky entry sits on a card (cause or board record).
        causes = load_causes(args)
        cls, status = e.get("classification_override") or e["classification"], e.get("status", "new")
        mine = card_type(e)
        if e.get("cause") in causes and mine:  # checked here so that --override alone cannot mix a cause either
            mixed = sorted(k for k, o in backlog.items()
                           if k != hits[0] and o.get("cause") == e["cause"] and card_type(o) not in (None, mine))
            if mixed:
                sys.exit(f"{hits[0]}: cause {e['cause']} holds {card_type(backlog[mixed[0]])} entries ({mixed[0]}), "
                         f"this entry is {mine}; a cause holds CI entries only, flaky entries only or state-leak "
                         "entries only")
            if mine != "ci" and causes[e["cause"]].get("actionable"):
                sys.exit(f"{hits[0]}: cause {e['cause']} has an actionable verdict, which only a CI card takes")
        if status == "triaged" and is_ci(e) and e.get("cause") not in causes:
            sys.exit(f"{hits[0]}: a triaged CI entry names its CI card: add --cause <slug> (create it with `cause`)")
        if status == "triaged" and cls == "real" and not is_ci(e):
            sys.exit(f"{hits[0]}: status triaged with class real; a real failure is --status not-flaky")
        if (status == "triaged" and cls in TEST_CLASSES and not is_ci(e) and e.get("cause") not in causes
                and not effective_board(e, causes)):
            sys.exit(f"{hits[0]}: a {cls} verdict names its cause: add --cause <slug> (create it with `cause`), "
                     "or claim a board record with --board")
    if args.fixed_by == "":
        e["fixed_by"] = {}
        e.pop("fix_check", None)  # its regressed runs were those of that fix
    elif args.fixed_by is not None or args.fix_commit:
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
    if e.get("inherited_from") and any(json.dumps(e.get(f), sort_keys=True) != v for f, v in was.items()):
        e.pop("inherited_from")  # an own decision: every inherited field is now this directory's
    jdump(outp(args, "backlog.json"), backlog)
    save_manual(args, backlog)
    write_stamp(args)
    print(f"{hits[0]}: status={e['status']} override={e['classification_override'] or '-'}"
          f"{' cause=' + e['cause'] if e.get('cause') else ''}"
          f"{' fixed_by=#' + str(e['fixed_by']['pr']) if (e.get('fixed_by') or {}).get('pr') else ''}", file=sys.stderr)


def cmd_cause(args):
    """Create or edit one cause of causes.json. A new slug needs --title and --mechanism; a board record is held by
    one cause at most (one card per record on the board)."""
    if not CAUSE_SLUG.match(args.slug) or BOARD_ID.match(args.slug):
        sys.exit(f"cause {args.slug!r}: a slug is lowercase letters, digits and hyphens, 40 characters at most, "
                 "and not shaped like a board id (a card id is the slug, or the board id for a record with no cause)")
    causes = jload(p(args, "causes.json"), {}) or {}
    c = dict(causes.get(args.slug) or {})
    new = args.slug not in causes
    for f in ("title", "mechanism", "fix_idea", "ticket"):
        if getattr(args, f, None) is not None:
            c[f] = getattr(args, f).strip()
    if args.evidence is not None:
        c["evidence"] = [x.strip() for x in args.evidence if x.strip()]
    if args.board is not None:
        if args.board and not BOARD_ID.match(args.board):
            sys.exit(f"cause --board {args.board!r}: a board record id looks like fix-12, ux-03 or fix-02-sqlcommon")
        held = sorted(s for s, o in causes.items() if s != args.slug and o.get("board") == args.board)
        if args.board and held:
            sys.exit(f"cause --board {args.board}: already held by cause {held[0]}")
        c["board"] = args.board
    actionable = getattr(args, "actionable", None)
    if (getattr(args, "by", None) is not None or getattr(args, "why", None) is not None) and actionable not in ("yes", "no"):
        sys.exit(f"cause {args.slug}: --by and --why go with --actionable yes|no")
    if actionable:
        if not ((args.by or "").strip() and (args.why or "").strip()):
            sys.exit(f"cause {args.slug}: --actionable {actionable} needs --by <who> and --why '<text>'")
        backlog = jload(outp(args, "backlog.json"), {}) or {}
        tests = sorted(k for k, o in backlog.items() if o.get("cause") == args.slug and not is_ci(o))
        if tests:
            sys.exit(f"cause {args.slug}: --actionable is for CI cards, and {tests[0]} is a test entry; a flaky entry "
                     "the team will not fix takes status wontfix")
        import datetime as dt
        c.update(actionable=actionable, actionable_by=args.by.strip(), actionable_why=args.why.strip(),
                 actionable_on=dt.datetime.now(dt.timezone.utc).date().isoformat())
    elif actionable == "":
        c.update({f: "" for f in ACTIONABLE_FIELDS})
    if new and not (c.get("title") and c.get("mechanism")):
        sys.exit(f"cause {args.slug}: a new cause needs --title and --mechanism")
    causes[args.slug] = {f: c.get(f, [] if f == "evidence" else "") for f in CAUSE_FIELDS}
    jdump(p(args, "causes.json"), causes)
    print(f"cause {args.slug}: {'created' if new else 'updated'}"
          f"{' (board ' + causes[args.slug]['board'] + ')' if causes[args.slug]['board'] else ''}"
          f"{' (ticket ' + causes[args.slug]['ticket'] + ')' if causes[args.slug]['ticket'] else ''}"
          f"{' (actionable ' + causes[args.slug]['actionable'] + ')' if causes[args.slug]['actionable'] else ''}", file=sys.stderr)


# ---------------------------------------------------------------- claim / close
CLAIM_TAKEN = 3  # exit code of `claim`: another board record holds the cause or entry (0 claimed, 1 error, 2 usage)
PUSH_ATTEMPTS = 5


def cmd_claim(args):
    """Record a board record on a cause or entry, on origin's main, and print one line."""
    code, line = claim(args)
    print(line)
    if code:
        sys.exit(code)


def claim(args):
    """(exit code, line) of cmd_claim."""
    if not BOARD_ID.fullmatch(args.board):
        sys.exit(f"claim --board {args.board!r}: a board record id looks like fix-12, ux-03 or fix-02-sqlcommon")

    def build(top, base, prefix, tmp):
        held, what, name, state = claim_record(args, top, base, prefix, tmp)
        if held and held != args.board:
            return CLAIM_TAKEN, f"already taken: {what} is {held}", {}, ""
        if held:
            return 0, f"claimed: {what} is {held} (already on main)", {}, ""
        return (0, f"claimed: {what} is {args.board}", {f"{prefix}/{name}": os.path.join(state, name)},
                f"[A] {os.path.basename(prefix)}: {args.board} claims {what}")
    return commit_on_main(args.dir, "claim", "claimed", build)


def commit_on_main(cwd, cmd, done, build):
    """(exit code, line). Commit files on origin's main and push them. `build(top, base, prefix, tmp)`, with `prefix` the path
    of `cwd` in the repository, reads commit `base` and returns (exit code, line, {path in the repository: file to
    commit there}, message); a code other than 0, or no file: nothing to commit. The commit is built on the main just
    fetched, with a temporary index, and pushed by its sha. So the checkout's branch, files, index and unpushed commits
    play no part, and a rejected push leaves nothing behind: the next attempt reads and commits again on the new main."""
    def git(*a, **kw):
        r = claim_git(top, *a, **kw)
        if r.returncode:
            sys.exit(f"{cmd}: {f'not known if {done}, run it again with the same id' if tried else f'nothing {done}'}, "
                     f"git {a[0]} failed: {' '.join(r.stderr.split())}")  # `tried`: a push whose answer was lost may have landed
        return r.stdout.strip()
    top, tried, refused = cwd, None, ""
    prefix = git("rev-parse", "--show-prefix").rstrip("/")
    top = git("rev-parse", "--show-toplevel")
    for _ in range(PUSH_ATTEMPTS):
        base = fetch_main(git)
        if base == tried:  # not a race: a hook, a permission, the network
            sys.exit(f"{cmd}: nothing {done}, push refused: {refused}")
        with tempfile.TemporaryDirectory() as tmp:
            code, line, files, message = build(top, base, prefix, tmp)
            if code or not files:
                return code, line if code else line + claim_take(top, base)
            env = {"GIT_INDEX_FILE": os.path.join(tmp, "index")}
            git("read-tree", base, env=env)
            for path, src in sorted(files.items()):
                blob = git("hash-object", "-w", "--no-filters", src)
                git("update-index", "--add", "--cacheinfo", f"100644,{blob},{path}", env=env)
            commit = git("commit-tree", "--no-gpg-sign", "-p", base, "-m", message, git("write-tree", env=env))
        push = claim_git(top, "push", "-q", "--no-follow-tags", "origin", f"{commit}:refs/heads/main")
        if push.returncode == 0:
            return 0, line + claim_take(top, commit)
        tried, refused = base, " ".join(push.stderr.split())
    sys.exit(f"{cmd}: main moved during each of {PUSH_ATTEMPTS} attempts: run it again with the same id")


def fetch_main(git):
    """The sha of origin's main, fetched. No tracking ref is written: sessions that fetch at the same time in one clone
    would fail on its lock."""
    base = git("ls-remote", "--exit-code", "origin", "refs/heads/main").split()[0]
    git("fetch", "-q", "--refmap=", "--no-tags", "--no-write-fetch-head", "origin", "refs/heads/main")
    return base


def files_of(top, rev, cmd):
    """(paths of commit `rev`, a function that reads one of them, None for a path it does not have)."""
    listing = claim_git(top, "ls-tree", "-r", "-z", "--name-only", rev)
    tracked = set(listing.stdout.split("\0"))

    def read(path):  # a file that main has but git cannot read must not pass for a missing one: it would be emptied
        data = git_show(top, rev, path) if path in tracked else None
        if listing.returncode or (data is None and path in tracked):
            sys.exit(f"{cmd}: cannot read {path} of origin's main: run it again with the same id")
        return data
    return tracked, read


def claim_git(cwd, *a, env=None):
    """One git call: English messages, no prompt, no identity guessed from the host name."""
    return subprocess.run(["git", "-C", cwd, "-c", "user.useConfigOnly=true", *a], capture_output=True, text=True,
                          env={**os.environ, "LC_ALL": "C", "GIT_TERMINAL_PROMPT": "0", **(env or {})})


def claim_record(args, top, rev, prefix, tmp):
    """(record already held or "", cause or entry, file name, copy of the state directory): the state directory of
    commit `rev` copied under `tmp`, with the claim written in the copy when no record is held. The directories that
    share its decisions (inherit_decisions_from, either way) are read too: the site shows their copies as one. Two that inherit
    from the same third one do not see each other."""
    import contextlib
    import io
    parent, name = os.path.split(prefix)
    tracked, read = files_of(top, rev, "claim")

    def copy(name, names=("scan.json", "manual.json", "causes.json")):
        ns = argparse.Namespace(dir=os.path.join(tmp, "scan", name), repo=None)
        os.makedirs(ns.dir)
        for n in names:
            data = read(f"{parent}/{name}/{n}")
            if data is not None:
                with open(p(ns, n), "wb") as f:
                    f.write(data)
        return ns

    def backlog_of(ns):
        load_repo_config(ns)
        ensure_out(ns)
        return jload(outp(ns, "backlog.json"), {})

    def other(boards):  # a record that is not the one asked for
        return next((b for b in boards if b not in (None, "", args.board)), "")
    entry = "#" in args.what  # an entry id is `key#sig`; a cause slug has no `#`
    inputs = [REPORT_INPUTS] if entry else []
    ns = copy(name, *inputs)
    vars(ns).update(dict.fromkeys(("status", "owner", "override", "notes", "append_notes", "cause", "fixed_by", "merged_at",
                                   "fix_commit", "all_sigs", "title", "mechanism", "fix_idea", "ticket", "evidence")),
                    slug=args.what, board=args.board)
    if not os.path.exists(p(ns, "scan.json")):
        sys.exit(f"claim: nothing claimed, {prefix} is not a scan directory on origin's main")
    sib = os.path.basename(sibling_dir(ns) or "")
    sib_ns = copy(sib, *inputs) if sib else None
    heirs = [copy(d) for d in sorted(x.split("/")[-2] for x in tracked if re.fullmatch(re.escape(parent) + "/[^/]+/scan.json", x))
             if json.loads(read(f"{parent}/{d}/scan.json")).get("inherit_decisions_from") == name and d not in (name, sib)]
    causes, kin = load_causes(ns), [k for k in (ns, sib_ns, *heirs) if k]
    with contextlib.redirect_stderr(io.StringIO()):
        if not entry:
            if args.what not in causes:
                sys.exit(f"claim: nothing claimed, {prefix}/causes.json on origin's main has no cause {args.what}")
            manuals = [jload(p(k, "manual.json"), {}) or {} for k in kin]
            members = {i for man in manuals for i, m in man.items() if m.get("cause") == args.what}
            held = causes[args.what].get("board") or other(
                [(load_causes(k).get(args.what) or {}).get("board") for k in kin]
                # a member claimed on its own, before it joined the cause or in a directory that shares decisions
                + [man[i].get("board") for man in manuals for i in sorted(members & set(man))
                   if man[i].get("status", "new") in OPEN_STATUSES])
            if not held and sib and args.what in load_causes(sib_ns):  # its card is the one the site shows
                sys.exit(f"claim: nothing claimed, cause {args.what} is in {sib}: claim it there")
            if not held:
                cmd_cause(ns)
            return held, args.what, "causes.json", ns.dir
        backlog = backlog_of(ns)
        try:
            hits = [args.what] if args.what in backlog else [k for k in sorted(backlog) if re.search(args.what, k)]
        except re.error as ex:
            sys.exit(f"claim: nothing claimed, {args.what!r} is no entry id and no regex: {ex}")
        if len(hits) != 1:
            sys.exit(f"claim: nothing claimed, {args.what!r} must select one entry, got {len(hits)}: {hits[:5]}")
        eid = hits[0]
        copies = [(name, backlog[eid], causes)]
        for h in heirs:  # the decision an heir took itself on this entry
            m = (jload(p(h, "manual.json"), {}) or {}).get(eid) or {}
            if m.get("status", "new") in OPEN_STATUSES:
                copies.append((os.path.basename(h.dir), m, load_causes(h)))
        held = effective_board(backlog[eid], causes) or other([effective_board(m, cs) for _, m, cs in copies])
        if not held:
            for d, m, cs in copies:
                if m.get("cause") in cs:
                    sys.exit(f"claim: nothing claimed, {eid} belongs to cause {m['cause']} ({d}): claim the cause")
            if sib and eid in backlog_of(sib_ns):  # its copy is the one the site shows
                sys.exit(f"claim: nothing claimed, {eid} is in {sib} too: claim it there")
            load_repo_config(ns)
            ns.match = "^" + re.escape(eid) + "$"
            cmd_annotate(ns)
        return held, eid, "manual.json", ns.dir


def claim_take(top, commit):
    """Fast-forward the checkout's branch to main, which now holds the commit. "" when done, else why not: it is
    published all the same. Never a real merge: when another git process holds the index lock, git leaves one half
    done (MERGE_HEAD with the old files), and the next commit of any session there would undo main's changes."""
    def git(*a):
        return claim_git(top, *a)
    why = ""
    if git("symbolic-ref", "-q", "HEAD").returncode:
        why = "detached HEAD"
    elif git("merge-base", "--is-ancestor", commit, "HEAD").returncode:
        if git("merge-base", "--is-ancestor", "HEAD", commit).returncode:
            why = "its branch has commits of its own"
        else:
            r = git("merge", "-q", "--ff-only", "--no-autostash", commit)
            # first paragraph only: for a held lock, the next one tells the reader to delete it
            why = " ".join(r.stderr.split("\n\n")[0].split()) or "git merge failed" if r.returncode else ""
    return f"; checkout not updated: {why}" if why else ""


LOG_ROW = re.compile(r"^\| *([a-z]+-\d+(?:-[a-z0-9]+)*) *\|", re.M)  # a fix-log line: a table row that starts with a board id


def record_num(i):
    """fix-47 for fix-47 and fix-47-82: the records of one fix, one per pull request."""
    return re.match(r"[a-z]+-\d+", i).group(0)


def cmd_close(args, here=None):
    """Mark the entries of merged fixes `fixed` on origin's main, with their pull request and merge commit, or list the
    records not closed. Prints one line, then one per entry that needs a look."""
    line, notes = close(args, here or os.path.dirname(os.path.abspath(__file__)))
    print("\n".join([line, *notes]))


def close(args, here):
    """(line, further lines) of cmd_close. Entries: those of status fix-proposed, which the fixer set on what its fix
    covers, held by the record (their own `board`, else their cause's). When the fix has other records, one per pull
    request, an entry held through its cause alone is only named: nothing says which of them fixed it."""
    bad = [i for i in args.ids + (args.others or []) if not BOARD_ID.fullmatch(i)]
    if bad:
        sys.exit(f"close: {bad[0]!r} is no board record id, e.g. fix-12, ux-03 or fix-02-sqlcommon")
    one = [o for o in ("pr", "also", "log", "log_file", "fixed_by", "merged_at", "fix_commit") if getattr(args, o)]
    if one and (len(args.ids) > 1 or args.list):
        sys.exit(f"close: --{one[0].replace('_', '-')} goes with one id, without --list")
    if (args.merged_at or args.fix_commit) and not args.fixed_by or args.fixed_by and not args.merged_at:
        sys.exit("close: --fixed-by, --merged-at and --fix-commit go together (--fix-commit may be absent)")
    if args.merged_at and not re.match(r"\d{4}-\d\d-\d\d(T|$)", args.merged_at):
        sys.exit(f"close: --merged-at {args.merged_at!r} is not an ISO 8601 date")
    wrong = [x for x in args.fix_commit or [] if not re.fullmatch(r"[^=]+=[0-9a-f]{7,40}", x)]
    if wrong:
        sys.exit(f"close: --fix-commit {wrong[0]!r} is not BRANCH=SHA")
    log_check("close", args, args.ids[0])
    try:
        also = re.compile(args.also) if args.also else None
    except re.error as ex:
        sys.exit(f"close: --also {args.also!r} is no regex: {ex}")
    notes, merges = [], {}

    def build(top, base, prefix, tmp):
        tracked, read = files_of(top, base, "close")
        states = close_states(tracked, read, prefix)
        prs = json.loads(read(f"{prefix}/pull-requests.json") or "{}")
        rows = claim_git(top, "grep", "-hE", r"^\| *[a-z]+-[0-9]", base, "--", "*.md")
        if rows.returncode > 1:
            sys.exit(f"close: nothing closed, git grep failed: {' '.join(rows.stderr.split())}")
        logged = set(LOG_ROW.findall(rows.stdout))
        known = {r for st in states.values() for _, r, _ in st["held"].values()} | {
            c.get("board") for st in states.values() for c in st["causes"].values()} | set(prs) | logged | set(
            args.ids) | set(args.others or [])
        notes.clear()
        if args.list:
            for i in args.ids:
                mark, ask, _, halves = close_entries(states, i, known)
                why = [f"entries fix-proposed: {len(mark)}"] * bool(mark) + [
                    f"entries to attribute to {' or '.join(sorted({i} | halves))} (--also): {len(ask)}"] * bool(ask) + [
                    "no fix-log row"] * (i not in logged)
                if why:
                    notes.append(f"{i}: {', '.join(why)}")
            return 0, f"not closed: {len(notes)} of {len(args.ids)}", {}, ""
        done, changed, picked, unsure = [], set(), [], False
        for i in args.ids:
            merges[i] = merge = merges.get(i) or close_merge(args, i, prs)
            mark, ask, rest, halves = close_entries(states, i, known)
            if also:
                pool = [(d, e) for d, st in states.items() for e, (_, r, _) in st["held"].items() if r == i or r in halves]
                extra = [x for x in pool if also.search(x[1]) and x not in mark]
                if not extra:
                    sys.exit(f"close: nothing closed, --also {args.also!r} selects no other entry of {' or '.join(sorted({i} | halves))}")
                ask, rest = [x for x in ask if x not in extra], [x for x in rest if x not in extra]
            else:
                extra = []
            count, repos = len(picked), {states[d]["scan"].get("repo", DEFAULT_REPO).lower() for d, _ in mark + extra}
            if not merge["repo"] and len(repos) > 1:
                sys.exit(f"close: nothing closed, {i} has entries of {' and '.join(sorted(repos))}: --pr says which one the merge is in")
            for d, e in mark + extra:
                scanned = states[d]["scan"].get("repo", DEFAULT_REPO)
                if merge["repo"] and merge["repo"].lower() != scanned.lower():
                    notes.append(f"left open, {d} scans {scanned}, not {merge['repo']}: {e}")
                    continue
                picked.append((d, e, merge["at"], (d, e) in extra))
                if close_entry(states[d]["manual"][e], merge, e):
                    changed.add(d)
            unsure = unsure or bool(ask)
            notes.extend(f"left open, {i} or {' or '.join(sorted(halves))}? (--also): {d} {e}" for d, e in ask)
            notes.extend(f"left open, {states[d]['manual'][e].get('status', 'new')}: {d} {e}" for d, e in rest)
            for d, st in states.items():
                for e, (own, r, status) in st["held"].items():
                    fb = st["manual"][e].get("fixed_by") or {}
                    if (halves and not own and status == "fixed" and (r == i or r in halves) and fb.get("pr") not in (None, merge["pr"])
                            and not set(merge["commits"].items()) <= set((fb.get("commits") or {}).items())):
                        notes.append(f"fixed by #{fb['pr']} only (--also if it needed {merge['name']} too): {d} {e}")
            if i not in logged and not args.log:
                notes.append(f"no fix-log row: {i}")
            done.append(f"{i} ({merge['name']}, entries: {len(picked) - count})")
        late = close_late(states, read, prefix, picked, tmp)
        held_back = [f"{d} {e} ({day})" for d, e, day, chosen in late if chosen]
        if held_back:
            sys.exit(f"close: nothing closed, --also takes no entry that failed after the merge day: {', '.join(held_back)}")
        notes.extend(f"failed after the merge, last on {day}: {d} {e}" for d, e, day, _ in late)
        files = {}
        for d in changed:
            files[f"{prefix}/{d}/manual.json"] = path = os.path.join(tmp, "new", d, "manual.json")
            jdump(path, states[d]["manual"])
        files.update(log_files(args, args.ids[0], read, tmp, "close"))
        return (0, f"{'closed' if files else 'not closed' if unsure else 'nothing to close'}: {', '.join(done)}", files,
                f"[A] {', '.join(args.ids)} closed")  # no pull request there: it would post a mention upstream
    _, line = commit_on_main(here, "close", "closed", build)
    return line, notes


def close_states(tracked, read, parent):
    """{state directory of the commit: its scan.json, manual.json and causes (over the sibling's), and `held`: entry id ->
    (own board, record that holds the entry, status)}."""
    def load(d, n):
        return json.loads(read(f"{parent}/{d}/{n}") or "{}")
    dirs = sorted(x.split("/")[-2] for x in tracked if re.fullmatch(re.escape(parent) + "/[^/]+/scan.json", x))
    states = {d: {n: load(d, f"{f}.json") for n, f in (("scan", "scan"), ("manual", "manual"), ("own", "causes"))} for d in dirs}
    for st in states.values():
        st["causes"] = {**states.get(st["scan"].get("inherit_decisions_from"), {}).get("own", {}), **st["own"]}
        st["held"] = {}
        for e, m in st["manual"].items():
            own = m.get("board") or ""
            holder = own or (st["causes"].get(m.get("cause") or "") or {}).get("board") or ""
            if holder:
                st["held"][e] = (own, holder, m.get("status", "new"))
    return states


def close_entries(states, i, known):
    """(entries record `i` closes, entries to attribute to one of the fix's records, its other open entries, the fix's
    other records). `known`: ids seen in the repository or given; the notes of the entries may name more."""
    held = [(d, e, *v) for d, st in states.items() for e, v in st["held"].items() if BOARD_ID.match(v[1])
            and record_num(v[1]) == record_num(i)]
    said = re.compile(re.escape(record_num(i)) + r"(?:-[a-z0-9]+)*\b")
    halves = {x for x in known if x and BOARD_ID.match(x) and record_num(x) == record_num(i)}
    halves |= {x for d, e, *_ in held for x in said.findall(states[d]["manual"][e].get("notes") or "")}
    halves.discard(i)
    mark, ask, rest = [], [], []
    for d, e, own, holder, status in held:
        if status == "fix-proposed" and halves and not own:
            ask.append((d, e))
        elif holder == i and status in OPEN_STATUSES:
            (mark if status == "fix-proposed" else rest).append((d, e))
    return mark, ask, rest, halves


def close_merge(args, i, prs):
    """The merge that fixed record `i`: {repo ("" when not known), pr, at, commits, name}."""
    ref = args.pr or prs.get(i) or ""
    if ref and not PR_REF.match(ref):
        sys.exit(f"close: {ref!r} is no pull request, e.g. owner/repo#123")
    gitlab = re.match(r"https://[^/]+/(.+?)/-/merge_requests/", ref)
    repo = gitlab.group(1) if gitlab else ref.split("#")[0]
    if args.fixed_by:
        commits = {b: sha[:11] for b, _, sha in (x.partition("=") for x in args.fix_commit or [])}
        return {"repo": repo, "pr": args.fixed_by, "at": args.merged_at, "commits": commits, "name": f"#{args.fixed_by}"}
    if gitlab:
        sys.exit(f"close: nothing closed, {i} is on a GitLab: give --fixed-by <issue number>, --merged-at and --fix-commit")
    if not ref:
        sys.exit(f"close: nothing closed, pull-requests.json has no {i}: give --pr <owner/repo#N>")
    try:
        pr = json.loads(gh("repos/{}/pulls/{}".format(*ref.split("#"))))
    except (RuntimeError, OSError) as ex:  # OSError: no gh
        sys.exit(f"close: nothing closed, {ref} cannot be read ({' '.join(str(ex).split())}): give --fixed-by, --merged-at "
                 "and --fix-commit")
    if not pr.get("merged_at"):
        sys.exit(f"close: nothing closed, {ref} is not merged ({pr.get('state')}): --pr names the one that replaced it")
    return {"repo": repo, "pr": pr["number"], "at": pr["merged_at"], "commits": {pr["base"]["ref"]: pr["merge_commit_sha"][:11]},
            "name": ref}


def close_entry(m, merge, eid):
    """Mark one manual.json entry fixed; True when it changed. An entry the fix's other pull request has already fixed
    keeps that number and takes this commit too."""
    before = json.dumps(m, sort_keys=True)
    old = m.get("fixed_by") or {}
    if m.get("status") == "fixed" and old:
        commits = dict(old.get("commits") or {})
        for b, sha in merge["commits"].items():
            was = commits.setdefault(b, sha)  # an older record may hold a shorter sha, or the head commit of the same request
            if old.get("pr") != merge["pr"] and not (was.startswith(sha) or sha.startswith(was)):
                sys.exit(f"close: nothing closed, {eid} already has the fix {commits[b]} on {b}, not {sha}")
        m["fixed_by"] = {**old, "commits": commits}
    else:
        m.update(status="fixed", fixed_by={"pr": merge["pr"], "merged_at": merge["at"], "commits": merge["commits"]})
        m.pop("regressed_runs", None)  # those of an older fix
    return json.dumps(m, sort_keys=True) != before


def close_late(states, read, parent, picked, tmp):
    """[(directory, entry, day of the last failure, chosen by --also)] for the entries that failed after the day of the
    merge, on a branch in scope; the copies a directory takes from this one's decision count."""
    want = {}
    for d, e, at, chosen in picked:
        for x, st in states.items():
            if x == d or st["scan"].get("inherit_decisions_from") == d and not has_decision(st["manual"].get(e) or {}):
                want.setdefault(x, {})[e] = (at, chosen)
    late = []
    for d, entries in sorted(want.items()):
        ns = argparse.Namespace(dir=os.path.join(tmp, "late", d))
        os.makedirs(ns.dir)
        for n in ("scan.json", "failures.jsonl", "runs.jsonl"):
            with open(p(ns, n), "wb") as f:
                f.write(read(f"{parent}/{d}/{n}") or b"")
        load_repo_config(ns)
        skip, last = states[d]["scan"].get("out_of_scope_branches", []), {}
        for r in load_failures(ns):
            e = f"{r['key']}#{r['sig']}"
            if e in entries and r["date"][:10] > entries[e][0][:10] and not out_of_scope(skip, r["branch"], r.get("base")):
                last[e] = max(last.get(e, ""), r["date"][:10])
        late += [(d, e, day, entries[e][1]) for e, day in sorted(last.items())]
    return late


def log_check(cmd, args, i):
    """Stop on --log and --log-file values that cannot be the fix-log row of record `i`."""
    if bool(args.log) != bool(args.log_file):
        sys.exit(f"{cmd}: --log and --log-file go together")
    if args.log_file and (os.path.isabs(args.log_file) or ".." in args.log_file.split("/") or not args.log_file.endswith(".md")):
        sys.exit(f"{cmd}: --log-file is a Markdown file, by its path from the repository's root")
    if args.log and i not in LOG_ROW.findall(args.log):
        sys.exit(f"{cmd}: --log has no table row that starts with | {i} |")
    hits = private_texts(args.log or "")
    if hits:
        sys.exit(f"{cmd}: private text in --log: {hits[0][1]}")


def log_files(args, i, read, tmp, cmd):
    """{path of the fix log: file with the row of record `i` added}; empty with no --log, or when it has the row."""
    if not args.log:
        return {}
    old = read(args.log_file)
    new = log_insert(old.decode("utf-8") if old is not None else None, i, args.log, args.log_file, cmd)
    if new is None:
        return {}
    path = os.path.join(tmp, "log.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write(new)
    return {args.log_file: path}


def log_insert(text, i, row, path, cmd="close"):
    """The fix log with the row of record `i` in its place, ids descending; None when it has one. No file yet: `row` is
    its whole text."""
    def rank(x):
        return int(re.search(r"\d+", x).group(0)), x
    if text is None:
        if not re.search(r"^\|[ :|-]+\|\s*$", row, re.M):
            sys.exit(f"{cmd}: nothing written, main has no {path}: check the path, or give --log the whole text of a new file, "
                     "table header included")
        return row.rstrip("\n") + "\n"
    if i in LOG_ROW.findall(text):
        return None
    row = row.strip()
    if "\n" in row:
        sys.exit(f"{cmd}: nothing written, {path} exists: --log is its one new row")
    lines = text.splitlines()
    rows = [(n, m.group(1)) for n, m in enumerate(map(LOG_ROW.match, lines)) if m]
    at = next((n for n, x in rows if rank(x) < rank(i)), rows[-1][0] + 1 if rows else next(
        (n + 1 for n, x in enumerate(lines) if re.fullmatch(r"\|[ :|-]+\|\s*", x)), None))
    if at is None:
        sys.exit(f"{cmd}: nothing written, {path} has no table")
    return "\n".join([*lines[:at], row, *lines[at:]]) + "\n"


def cmd_release(args, here=None):
    """Take a board record off its causes and open entries on origin's main, so that another fixer can claim them. Prints one
    line, then one per entry that needs a look."""
    line, notes = release(args, here or os.path.dirname(os.path.abspath(__file__)))
    print("\n".join([line, *notes]))


def release(args, here):
    """(line, further lines) of cmd_release: the inverse of `claim`, for a fix that ended with nothing merged. A closed entry
    (fixed, wontfix, not-flaky) keeps the record: it says what was decided."""
    import datetime as dt
    i, why = args.id, " ".join((args.why or "").split())
    if not BOARD_ID.fullmatch(i):
        sys.exit(f"release: {i!r} is no board record id, e.g. fix-12, ux-03 or fix-02-sqlcommon")
    if not why:
        sys.exit("release: --why says in one line what was tried and why it ended")
    hits = private_texts([why, args.branch or ""])
    if hits:
        sys.exit(f"release: private text in --why or --branch: {hits[0][1]}")
    log_check("release", args, i)
    day = dt.datetime.now(dt.timezone.utc).date().isoformat()
    said = f"earlier attempt {i}{f' (branch {args.branch})' if args.branch else ''}, released: {why}"
    notes = []

    def build(top, base, prefix, tmp):
        tracked, read = files_of(top, base, "release")
        states, files, freed, entries = close_states(tracked, read, prefix), {}, set(), 0
        notes.clear()

        def put(d, name, value):
            files[f"{prefix}/{d}/{name}"] = path = os.path.join(tmp, "new", d, name)
            jdump(path, value)
        for d, st in states.items():
            slugs = [s for s, x in st["own"].items() if x.get("board") == i]
            for s in slugs:
                st["own"][s].update(board="", evidence=[*(st["own"][s].get("evidence") or []), f"{day}: {said}"])
            if slugs:
                freed.update(slugs)
                put(d, "causes.json", st["own"])
        for d, st in states.items():
            mine = [e for e, (_, holder, status) in st["held"].items() if holder == i and status in OPEN_STATUSES]
            for e in mine:
                m = st["manual"][e]
                m.pop("board", None)
                if m.get("status") == "fix-proposed":
                    m["status"] = "triaged"
                m["notes"] = f"{m['notes']}\n{day}: {said}" if m.get("notes") else f"{day}: {said}"
                if m.get("cause") not in st["causes"]:
                    notes.append(f"no cause, so no card in To fix (annotate --cause): {d} {e}")
            if mine:
                entries += len(mine)
                put(d, "manual.json", st["manual"])
            notes.extend(f"still held by {holder}: {d} {e}" for e, (own, holder, status) in st["held"].items()
                         if own and holder != i and status in OPEN_STATUSES and st["manual"][e].get("cause") in freed)
        files.update(log_files(args, i, read, tmp, "release"))
        return (0, f"released: {i} (causes: {len(freed)}, entries: {entries})" if freed or entries else
                f"nothing to release: {i} holds no cause and no open entry", files, f"[A] {i} released")
    _, line = commit_on_main(here, "release", "released", build)
    return line, notes


def cmd_fix_states(args, here=None):
    """Write fix-states.json, the coarse state of every board record, on origin's main. Prints one line, then one per
    record that ended unmerged and still holds open entries: decide them (`release`, `close --pr`, or a verdict)."""
    line, notes = write_fix_states(args, here or os.path.dirname(os.path.abspath(__file__)))
    print("\n".join([line, *notes]))


def read_stages(path):
    """{board id: stage} from the saved answer of a query of all the board's records (one JSON document per line, {"id",
    "data": {"stage"}}; other lines are left out), or from a JSON object {id: stage}."""
    with open(path, encoding="utf-8") as f:
        text = f.read()

    def parsed(x):
        try:
            return json.loads(x)
        except ValueError:
            return None
    whole = parsed(text)
    if isinstance(whole, dict) and whole and all(isinstance(v, str) for v in whole.values()):
        return whole
    docs = [x for x in map(parsed, text.splitlines()) if isinstance(x, dict) and isinstance(x.get("data"), dict) and x.get("id")]
    return {x["id"]: x["data"].get("stage") or "" for x in docs}


def write_fix_states(args, here):
    """(line, further lines) of cmd_fix_states. Every record is needed: one left out would show as if it had no state."""
    import datetime as dt
    stages = read_stages(args.records)
    if not stages:
        sys.exit(f"fix-states: nothing written, {args.records} holds no board record")
    bad = sorted(f"{i} ({stage or 'no stage'})" for i, stage in stages.items() if not BOARD_ID.match(i) or stage not in STAGE_STATES)
    if bad:
        sys.exit(f"fix-states: nothing written, not a board id with a known stage: {', '.join(bad)}")
    new = {"read_on": dt.datetime.now(dt.timezone.utc).date().isoformat(),
           "states": {i: STAGE_STATES[stage] for i, stage in sorted(stages.items())}}
    notes = []

    def build(top, base, prefix, tmp):
        tracked, read = files_of(top, base, "fix-states")
        old, prs = (json.loads(read(f"{prefix}/{n}") or "{}") for n in ("fix-states.json", "pull-requests.json"))
        missing = sorted((set(old.get("states") or {}) | set(prs)) - set(stages))
        if missing:
            sys.exit(f"fix-states: nothing written, not all the board's records: {', '.join(missing)} missing. Query them all, with no "
                     "filter; for a record deleted from the board, delete its line in fix-states.json and pull-requests.json first")
        open_ = collections.Counter(holder for st in close_states(tracked, read, prefix).values()
                                    for _, holder, status in st["held"].values() if status in OPEN_STATUSES)
        notes[:] = [f"ended ({stages[i]}), entries still open: {i} ({n})" for i, n in sorted(open_.items())
                    if new["states"].get(i) in ("closed", "already-fixed", "dropped")]
        if old == new:
            return 0, "fix-states: up to date", {}, ""
        path = os.path.join(tmp, "fix-states.json")
        jdump(path, new)
        return 0, f"fix-states: {len(stages)} records written", {f"{prefix}/fix-states.json": path}, "[A] Fix states read from the board"
    _, line = commit_on_main(here, "fix-states", "written", build)
    return line, notes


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
    broken = {b["run_id"]: b for b in (jload(outp(args, "broken_runs.json"), {}) or {}).get("runs", [])}
    for rid in [args.run] if args.run else [rid for rid, r in ledger.items() if args.job in (r.get("failed_job_ids") or [])]:
        if rid in broken:
            print(f"run {rid}: left out of the backlog, {broken[rid]['entries']} entries failed in it, more than scan.json "
                  "broken_run_max_entries (out/broken_runs.json)")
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
        latest = sorted(e["occurrences"], key=lambda o: (o["date"], o["run_id"], o["job_id"]))[-args.occurrences:]
        for o in latest if args.occurrences else ():
            print(f"  {o['date']} {o['branch']} {o['sha'][:10]} run {o['run_id']} job {o['job_id']} {o['job']}")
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
    for eid in with_progress("backfill: entries", sorted(backlog)):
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
def kb_patterns(path, section="6"):
    """Rows of the pattern table under the `## <section>. ` heading (see pattern_rows for the files that hold one):
    (first cell, second cell, third cell, literal fragments to look for, line)."""
    if not os.path.exists(path):
        return []
    text = open(path, encoding="utf-8").read()
    m = re.search(rf"^## {re.escape(section)}\. .*?$(.*?)(?=^## |\Z)", text, re.M | re.S)
    rows = []
    first = text[:m.start(1)].count("\n") + 1 if m else 0
    for n, line in enumerate(m.group(1).splitlines() if m else [], first):
        cells = [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", re.sub(r"^\||(?<!\\)\|$", "", line.strip()))]
        if len(cells) < 3 or cells[0] in ("Signature", "") or set(cells[0]) <= set("-"):
            continue
        frags = []
        for f_ in re.findall(r"`([^`]+)`", cells[0]):
            f_ = re.split(r"[\"(]", f_)[0].strip()
            if len(f_) >= 10:
                frags.append(f_)
        rows.append((cells[0], cells[1], cells[2], frags, n))
    return rows


def pattern_rows(kb_path):
    """[(file, kb_patterns row)] of every pattern table: the method's PATTERNS.md (section 1), then the analysis's
    own, next to its KNOWLEDGE.md: section 6 of that file when it has one, and section 1 of each
    targets/<stack>/PATTERNS.md. An analysis keeps its rows in either place, or in both."""
    tables = [(os.path.abspath(default_patterns()), "1"), (kb_path, "6")]
    tables += [(f, "1") for f in sorted(glob.glob(os.path.join(os.path.dirname(kb_path), "targets", "*", "PATTERNS.md")))]
    return [(path, row) for path, section in tables for row in kb_patterns(path, section)]


def pattern_label(path, kb_path):
    """How a brief names a pattern file: targets/<stack>/PATTERNS.md, or the bare name of one at the root."""
    rel = os.path.relpath(path, os.path.dirname(kb_path)).replace(os.sep, "/")
    return rel if rel.startswith("targets/") else os.path.basename(path)


def repro_notes(repro_dir):
    """[(path relative to the KB root, text)] of every repro/<slug>/README.md (long investigation notes)."""
    out_ = []
    for path in sorted(glob.glob(os.path.join(repro_dir, "*", "README.md"))):
        with open(path, encoding="utf-8") as f:
            out_.append((os.path.relpath(path, os.path.dirname(repro_dir)).replace(os.sep, "/"), f.read()))
    return out_


def note_named(first_line, board):
    """Whether the first line of an investigation note names the board record: its whole id (`# fix-12: …`), or `fix #12`,
    an older form of fix-12. The number alone is not enough: every stack has its own 12."""
    ids = [re.escape(board)] + ([rf"fix #0*{board[4:].lstrip('0')}"] if re.fullmatch(r"fix-0*[1-9]\d*", board) else [])
    return bool(board) and bool(re.search(rf"(?<![\w-])(?:{'|'.join(ids)})(?![\w-])", first_line))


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


def test_file(e):
    """The file of an entry's test: the one its JUnit report names (`component`, GitLab), else test_path's guess."""
    return e.get("component") if on_gitlab() else test_path(e["key"])


# A watch (status triaged, class unknown, no board record) with no failure in the WATCH_DAYS days before scan.json
# `until` leaves the candidates: GitHub keeps job logs about 90 days (PROTOCOL.md section 0, log retention).
WATCH_DAYS = 90


def watch_cutoff(scan):
    """The first day a watch's last failure must reach to stay a candidate: WATCH_DAYS before scan.json `until`
    (the scan's end, so a rebuild on another day files the same way); '' (no expiry) without `until`."""
    import datetime as dt
    until = scan.get("until") or ""
    return (dt.date.fromisoformat(until) - dt.timedelta(days=WATCH_DAYS)).isoformat() if until else ""


def watch_expired(e, occ, cutoff):
    """A watch (status triaged, class unknown, no board record) whose in-scope occurrences `occ` all predate `cutoff`."""
    cls = e.get("classification_override") or e["classification"]
    return bool(cutoff and occ and e.get("status") == "triaged" and cls == "unknown" and not e.get("board")
                and max(o["date"][:10] for o in occ) < cutoff)


def in_scope(e, skip):
    """The entry's occurrences outside the out-of-scope branches (scan.json out_of_scope_branches)."""
    return [o for o in e["occurrences"] if not out_of_scope(skip, o["branch"], o.get("base"))]


def candidate_scopes(e, skip=(), cutoff=""):
    """(scope suffix, occurrences) pairs that make this entry a candidate.
    Occurrences on out-of-scope branches (scan.json out_of_scope_branches) never count. `cutoff`: watch_cutoff."""
    cls = e.get("classification_override") or e["classification"]
    if cls not in TEST_CLASSES + ("unknown",) or e["kind"] in ("infra", "unattributed", "setup", "fatal", "notice"):
        return []
    occ = in_scope(e, skip)
    if not occ or watch_expired(e, occ, cutoff):
        return []
    if e.get("status", "new") in OPEN_STATUSES:
        return [("", occ)]
    opn = [b for b in (e.get("fix_check") or {}).get("open_branches") or [] if b not in skip]
    if opn:
        return [("--open-" + "-".join(opn), [o for o in occ if (o.get("base") or o["branch"]) in opn])]
    return []


def default_kb():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "KNOWLEDGE.md")


def default_patterns():
    """The method's patterns that name no target, next to the analysis's KNOWLEDGE.md."""
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "PATTERNS.md")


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


def single_branch_noise(items, passed, min_branches, maintained=None):
    """(entry id, scope) pairs not written as candidates (scan.json candidate_min_branches; 0 = off): the test class
    + signature group (the entry alone for a key without `::`) failed on fewer than `min_branches` distinct branches
    (for PR runs, `<owner>:<head branch>`), never on a maintained branch (`maintained`, a compiled regex), and never
    in a run that passed on re-run (`passed`: passed_ids), and the entry is not annotated (status new, no owner, board, notes or override).
    These are the bugs of the feature / PR branch."""
    if not min_branches:
        return set()
    def group(eid, e):
        return (e["key"].split("::")[0], e["sig"]) if "::" in e["key"] else (eid,)
    branches, rerun = {}, set()
    for eid, e, scope, occ, meth in items:
        g = group(eid, e)
        branches.setdefault(g, set()).update(o["branch"] for o in occ)
        if any(passed_on_rerun(o, passed) or maintained and maintained.search(o["branch"] or "") for o in occ):
            rerun.add(g)  # a re-run pass or a maintained branch keeps the group
    return {(eid, scope) for eid, e, scope, occ, meth in items
            if len(branches[group(eid, e)]) < min_branches and group(eid, e) not in rerun
            and e.get("status", "new") == "new"
            and not any(e.get(k) for k in ("owner", "board", "notes", "classification_override"))}


def candidate_items(args, backlog, scan):
    """(items, noise, min_branches): the (entry id, entry, scope, occurrences, method) tuples of the entries that have a
    candidate scope (candidate_scopes), and the (entry id, scope) pairs of them that get no candidate file
    (single_branch_noise, scan.json candidate_min_branches). Used by `candidates`, and by `link` to skip the noise."""
    skip = tuple(scan.get("out_of_scope_branches", []))
    items = []
    for eid in sorted(backlog):
        e = backlog[eid]
        for scope, occ in candidate_scopes(e, skip, watch_cutoff(scan)):
            meth = (e["key"].split("::", 1)[1] if "::" in e["key"]
                    else re.sub(r"\W+", "-", e["key"].split(" › ", 1)[1]).strip("-")[-90:].strip("-") if " › " in e["key"]
                    else re.sub(r"\W+", "-", e["key"]).strip("-"))
            items.append((eid, e, scope, occ, meth))
    min_br = int(scan.get("candidate_min_branches") or 0)
    maintained = re.compile(CFG.get("maintained_branches_regex") or (
        "^(" + "|".join(re.escape(b) for b in scan["maintained_branches"]) + ")$" if scan.get("maintained_branches")
        else DEFAULT_MAINTAINED))
    noise = single_branch_noise(items, passed_ids(load_ledger(args)),
                                min_br, maintained)
    return items, noise, min_br


def effective_board(e, causes):
    """The board record of an entry: its cause's (causes.json `board`) when the cause has one, else its own `board`."""
    return (causes.get(e.get("cause") or "") or {}).get("board") or e.get("board") or ""


# The [group, subgroup] pairs board_group returns; the site's page lists each, SITE_SPLITS applied (selftest board_groups).
BOARD_GROUPS = (("regressed", "again"), ("regressed", "open"), ("board", ""), ("analyzed", ""), ("ci", ""),
                ("triaged", "inconclusive"), ("todo", "flakysig"), ("todo", "unknown"), ("todo", "ci"),
                ("todo", "nocause"), ("others", "realsig"), ("others", "ruled"), ("others", "expired"),
                ("others", "fixed"), ("others", "unattributed"))
# Pairs the site shows in parts, which `pages` tells apart (site_group) once the state directories are merged.
FIX_FOLDS = ("wip", "open", "already-open", "hold", "merged", "closed", "release")
SITE_SPLITS = {("board", ""): FIX_FOLDS, ("others", "fixed"): ("fixed-here", "fixed-elsewhere")}
# Board stage -> the state fix-states.json holds: all the public repository and site know of a stage.
STAGE_STATES = {
    **dict.fromkeys(("investigating", "fix-proposed", "in-review", "rework", "green"), "wip"),
    **dict.fromkeys(("created", "ci-failed", "waiting-for-review", "commented", "commented-action", "requested-change"), "open"),
    **dict.fromkeys(("on-hold", "maintainer-hold"), "hold"),
    "merged": "merged", "rejected": "closed", "already-fixed": "already-fixed", "already-open": "already-open",
    "dropped": "dropped"}


def board_group(e, causes=None, skip=(), cutoff=""):
    """[group, subgroup] of a backlog entry on the Candidates site, by its next action. First match wins. A
    cause slug that `causes` does not hold counts as no cause. `skip` and `cutoff` as for candidate_scopes, whose
    rule decides the fixed entries a fix does not reach and the expired watches."""
    causes = causes or {}
    status = e.get("status") or "new"
    cls = e.get("classification_override") or e["classification"]
    if status == "regressed":
        return ["regressed", "again"]
    if status == "fixed":
        return ["regressed", "open"] if candidate_scopes(e, skip, cutoff) else ["others", "fixed"]
    if is_ci(e) and e.get("cause") in causes:
        return ["ci", ""]
    held = effective_board(e, causes)
    if (held or e.get("cause") in causes) and status in ("not-flaky", "wontfix"):  # ruled: no longer on its card
        return ["others", "ruled"]
    if held:
        return ["board", ""]
    if e.get("cause") in causes:
        return ["analyzed", ""]
    if is_ci(e):
        return ["others", "ruled"] if status in ("not-flaky", "wontfix") else ["todo", "ci"]
    if e["kind"] == "unattributed":
        return ["others", "unattributed"]
    if status == "new":
        return ["others", "realsig"] if cls == "real" else ["todo", "flakysig" if cls in TEST_CLASSES else "unknown"]
    if status in ("not-flaky", "wontfix") or cls == "real":
        return ["others", "ruled"]
    if cls in TEST_CLASSES:  # a verdict with no cause: annotate refuses one since 2026-12-10, older ones remain
        return ["todo", "nocause"]
    return ["others", "expired"] if watch_expired(e, in_scope(e, skip), cutoff) else ["triaged", "inconclusive"]


FIXER_PROMPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixer-prompt.md")


def fixer_template():
    """(template, type notes) of fixer-prompt.md for cause_groups. The file's parts, split by `---` lines: what it
    documents, the template, the sentence {type_note} takes on a state-leak card."""
    with open(FIXER_PROMPT, encoding="utf-8") as f:
        _, template, leak_note = f.read().split("\n---\n", 2)
    return template, {"state-leak": " ".join(leak_note.split())}


CI_FIRST = ("torule", "repeat")  # CI card states shown first: a verdict to give, a "no" that failed again


def ci_state(card):
    """State of a CI environment card from its cause's verdict: `torule` (none), `fix` (yes), `repeat` (no, and a
    member failed on a UTC day strictly after `actionable_on`), `parked` (no, no failure since)."""
    v = card.get("actionable") or ""
    if v == "yes":
        return "fix"
    if v == "no":
        return "repeat" if (card.get("last_seen") or "")[:10] > (card.get("actionable_on") or "") else "parked"
    return "torule"


def sort_cards(cards):
    """Failures, then last failure; CI cards to rule or failing again after a "no" before the other CI cards."""
    cards.sort(key=lambda g: g.get("last_seen") or "", reverse=True)
    cards.sort(key=lambda g: -int(g.get("failures") or 0))
    cards.sort(key=lambda g: (g.get("group") or [""])[0] == "ci" and (g["group"] + [""])[1] not in CI_FIRST)


def cause_groups(records, causes, template, type_notes=None, state_dir=""):
    """The cards of the Candidates site (groups.json) from the records of candidates.json and others.json: one per
    board record (id: the cause slug that holds it, else the record id), one per cause with no board record, and one
    per CI cause (group `ci`, its board record shown on it). Only records of the `board`, `analyzed` and `ci` groups
    are members, so a card whose members are all fixed is not written. `type`: `ci`, `state-leak` (a member of class
    state-leak) or `flaky`. `ticket`: the cause's (the analysis's pre-fix gate; a page may hold the fixer prompt back
    until it is set). A CI card carries the cause's ACTIONABLE_FIELDS and its state (ci_state) as subgroup.
    `prompt` (test cards with no board record): `template` with {slug}, {title}, {mechanism}, {fix_idea}, {evidence},
    {members}, {entries}, {failures}, {ticket}, {repo}, {dir}, and {type_note}: `type_notes[type]` after a space,
    empty for a type with none."""
    held = {c["board"]: s for s, c in causes.items() if c.get("board")}
    cards = {}
    for r in records:
        if r["group"][0] == "ci":
            cards.setdefault(r["cause"], []).append(r)
        elif r["group"][0] in ("board", "analyzed"):
            cards.setdefault(held.get(r["board"], r["board"]) if r["board"] else r["cause"], []).append(r)
    out = []
    for gid in sorted(cards):
        members, c = cards[gid], causes.get(gid) or {}
        ids = sorted(f"{r['test']}#{r['sig']}" for r in members)
        ci = any(r["group"][0] == "ci" for r in members)
        typ = "ci" if ci else "state-leak" if any(r.get("class") == "state-leak" for r in members) else "flaky"
        g = {"id": gid, "board": members[0]["board"], "group": ["board" if members[0]["board"] else "analyzed", ""],
             "type": typ,
             "title": c.get("title", ""), "mechanism": c.get("mechanism", ""), "evidence": c.get("evidence", []),
             "fix_idea": c.get("fix_idea", ""), "ticket": c.get("ticket", ""), "members": ids, "entries": len(ids),
             "failures": sum(r["occurrences"] for r in members), "last_seen": max(r["last_seen"] for r in members),
             "branches": sorted({b for r in members for b in r["branches"]}, key=lambda b: (branch_version(b), b))}
        vals = {"slug": gid, "title": g["title"], "mechanism": g["mechanism"], "fix_idea": g["fix_idea"] or "—",
                "evidence": "\n".join(f"- {x}" for x in g["evidence"]) or "- —",
                "members": "\n".join(f"- `{i}`" for i in ids), "entries": str(len(ids)),
                "failures": str(g["failures"]), "ticket": g["ticket"] or "none", "repo": REPO or "", "dir": state_dir,
                "type_note": (" " + (type_notes or {})[typ]) if (type_notes or {}).get(typ) else ""}
        if ci:
            g.update({f: c.get(f, "") for f in ACTIONABLE_FIELDS})
            g["group"] = ["ci", ci_state(g)]
        g["prompt"] = "" if ci or g["board"] or not c else re.sub(r"\{(\w+)\}", lambda m: vals.get(m.group(1), m.group(0)),
                                                                   template).strip() + "\n"
        out.append(g)
    sort_cards(out)
    return out


def cmd_candidates(args):
    ensure_out(args)
    backlog = jload(outp(args, "backlog.json"), {}) or {}
    broken = jload(outp(args, "broken_runs.json"), {}) or {}
    causes = load_causes(args)
    lost = sorted(eid for eid, e in backlog.items() if e.get("cause") and e["cause"] not in causes)
    if lost:
        print(f"warning: {len(lost)} entries name a cause missing from causes.json (shown without it): "
              f"{', '.join(lost[:5])}", file=sys.stderr)
    kb_path = os.path.abspath(args.kb or default_kb())
    kb = pattern_rows(kb_path)
    notes = repro_notes(os.path.join(os.path.dirname(kb_path), "repro"))
    scan = jload(p(args, "scan.json"), {}) or {}
    skip, cutoff = tuple(scan.get("out_of_scope_branches", [])), watch_cutoff(scan)
    outdir = outp(args, "candidates")
    os.makedirs(outdir, exist_ok=True)
    written, index = set(), []
    items, noise, min_br = candidate_items(args, backlog, scan)
    items = [x for x in items if (x[0], x[2]) not in noise]
    fnames, shared = candidate_fnames(items)
    for eid, e, scope, occ, meth in with_progress("candidates: files", items):
        fname = fnames[(eid, scope)]
        written.add(fname)
        cls = e.get("classification_override") or e["classification"]
        fb = e.get("fixed_by") or {}
        branches = sorted({o["branch"] for o in occ}, key=lambda b: (branch_version(b), b))
        text = " ".join([e["key"]] + [o["excerpt"] for o in occ])
        kb_hits = [(path, r) for path, r in kb if any(f_ in text for f_ in r[3])]
        windows_only = all("windows" in o["workflow"] for o in occ)
        tp = test_file(e)
        lines = [
            f"# {e['key']}", "",
            "<!-- generated by flaky_scan.py candidates; do not edit: set manual fields with `annotate` (manual.json) -->", "",
            "| field | value |", "|---|---|",
            f"| test | `{md(e['key'])}` |",
            f"| signature | `{e['sig']}` (entry id `{md(eid)}`) |",
            f"| class | {cls} ({md(e['reason'])}) |"] + [
            f"| suggested verdict | real, rule {s['rule']}: {md(s['evidence'])}. Confirm: `flaky_scan.py annotate "
            f"--accept-suggested {s['rule']} --owner <you> --match '^{re.escape(eid)}$'` |" for s in e.get("suggested") or []] + [
            f"| status | {e.get('status', 'new')}{' (scope: branches ' + ', '.join(branches) + ' not reached by the fix)' if scope else ''} |",
            f"| owner | {md(e.get('owner')) or '—'} |",
            f"| board record | {md(effective_board(e, causes)) or '— (not picked)'} |",
            f"| cause | {('`' + e['cause'] + '`: ' + md(causes[e['cause']]['title'])) if e.get('cause') in causes else '—'} |",
            f"| branches | {', '.join(branches)} |",
            f"| first / last seen | {min(o['date'] for o in occ)} / {max(o['date'] for o in occ)} |", "",
            "## Occurrences", "",
            "| run | job | branch | job name | sha | date | excerpt |", "|---|---|---|---|---|---|---|"]
        for o in sorted(occ, key=lambda o: (o["date"], o["run_id"], o["job_id"])):
            lines.append(f"| [{o['run_id']}]({run_url(o['run_id'], o.get('project'))}) "
                         f"| [{o['job_id']}]({job_url(o['run_id'], o['job_id'], o.get('project'))}) "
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
            lines.append(f"- REGRESSED after the fix in runs {', '.join(map(str, chk['regressed_runs']))}"
                         + ("." if fb.get("commits") else " (pushes on the base branch after the merge date: no fix "
                            "commit is recorded, so no commit was checked; `annotate --fix-commit` to check them)."))
        if not fb.get("pr"):
            lines.append("- No upstream fix recorded.")
        lines.append("- Pattern rows (PATTERNS.md, KNOWLEDGE.md key Patterns): " + (
            "; ".join(f"[{pattern_label(path, kb_path)} line {r[4]}]({os.path.relpath(path, outdir).replace(os.sep, '/')}) "
                      f"(`{md(r[3][0][:60]) if r[3] else '?'}`)" for path, r in kb_hits)
            if kb_hits else "none matched"))
        cls_short = e["key"].split("::")[0].split("\\")[-1] if "::" in e["key"] else None
        held_by = effective_board(e, causes)
        note_hits = [n_ for n_, text_ in notes if (cls_short and f"{cls_short}::{meth}" in text_)
                     or note_named(text_.split("\n", 1)[0], held_by)]
        lines.append("- Investigation notes: " + (", ".join(
            f"[{n_}]({os.path.relpath(os.path.join(os.path.dirname(kb_path), n_), outdir).replace(os.sep, '/')})"
            for n_ in note_hits) if note_hits else "none (write one from `repro/TEMPLATE.md` when you investigate)"))
        lines += ["", "## Worker brief", "",
                  (f"- Base branch: **{scan['base_branch']}** (scan.json `base_branch`; the repository's checklist decides, "
                   "PROTOCOL.md section 1 step 3)." if scan.get("base_branch") else
                   f"- Base branch to try: **{branches[0]}** (lowest branch with an occurrence); first check lower maintained "
                   f"branches with `git show upstream/<branch>:{tp or '<test file>'}` (PROTOCOL.md section 1 step 3)."),
                  f"- Test: `{tp}`" if tp else f"- Signature `{md(e['key'])}` is not a single test: find the failing test in the run logs first.",
                  "- Duplicates first, before any investigation: someone else's pull request, open, draft, merged or closed, and issues, by method "
                  "name (PROTOCOL.md section 1 step 2 and \"Someone else's pull request\"). An open one that is not a draft stops the work.",
                  "- Intent first: write what the test must catch before the mechanism (PROTOCOL.md section 1, step 0b).",
                  "- Repro: " + ("Windows only: KNOWLEDGE.md key Windows repro (fork Actions). " if windows_only else "")
                  + "Inject the delay, clock shift or leftover state at the suspected point rather than looping "
                  "(PATTERNS.md section 2).",
                  "- Done when: the reviewer answered GREEN and the session pushed the fix branch, or the entry is rejected; `flaky_scan.py annotate "
                  f"'{(re.escape(e['key'].split('::')[0].split(chr(92))[-1] + '::') if (eid, scope) in shared else '') + meth + '#' + e['sig'] if '::' in e['key'] else re.escape(eid)}' --status fix-proposed|wontfix --owner <you> --append-notes ... [--board <id>]` is committed (`manual.json`), "
                  "and the board record is updated."]
        with open(os.path.join(outdir, fname), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        index.append((fname, e, cls, branches, occ))
    for old in sorted(glob.glob(os.path.join(outdir, "*.md"))):
        if os.path.basename(old) not in written and os.path.basename(old) != "README.md":
            os.remove(old)
    out = ["# Flaky candidates", "",
           "Generated by `flaky_scan.py candidates` (part of `all`): one file per open flaky/unknown entry "
           "(status new, triaged, fix-proposed or regressed, or a branch a fix does not reach; no kind fatal, unattributed, "
           "infra, setup or notice). Do not edit; use `annotate`. "
           + (f"A watch (status triaged, class unknown, no board record) with no failure since {cutoff} "
              f"({WATCH_DAYS} days before scan.json `until`) is not listed. " if cutoff else "") +
           "The fixer gate counts failures summed over a cause group (groups.json); a row with 1 failure and no cause passes it "
           "only with a pattern row (PATTERNS.md, KNOWLEDGE.md key Patterns) or a sibling fix "
           "(PROTOCOL.md section 1, gate)."
           + (f" Out-of-scope branches (scan.json): {', '.join(skip)}." if skip else "")
           + (f" Not listed, no file: {len(noise)} entries whose test class + signature failed on fewer than {min_br} "
              "branches and never in a run that passed on re-run (scan.json `candidate_min_branches`; on PR runs, "
              "the PR's own bugs). See ../BACKLOG.md for them." if noise else "")
           + (f" Left out of the backlog: {len(broken['runs'])} runs broken as a whole, more than {broken['limit']} "
              "distinct entries failed in each, on a branch that is not maintained (scan.json `broken_run_max_entries`); "
              f"{broken['entries_left_out']} entries failed only there. See ../broken_runs.json for the runs."
              if broken.get("runs") else ""), "",
           "| file | test | sig | class | status | branches | occ | last seen | board |", "|---|---|---|---|---|---|---|---|---|"]
    def row(fname, e, cls, branches, occ):
        return (f"| [{fname}]({fname}) | `{md(e['key'].split(chr(92))[-1])}` | {e['sig']} | {cls} | {e.get('status', 'new')} "
                f"| {', '.join(branches)} | {len(occ)} | {max(o['date'] for o in occ)} | {md(effective_board(e, causes)) or '—'} |")
    out += [row(*x) for x in sorted(index, key=lambda x: (-len(x[4]), x[0]))]
    with open(os.path.join(outdir, "README.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    # Data for the Candidates site: one record per line.
    recs = [{"repo": REPO, "file": fname, "test": e["key"], "sig": e["sig"], "class": cls, "status": e.get("status", "new"),
             "group": board_group(e, causes, skip, cutoff), "board": effective_board(e, causes),
             "cause": e["cause"] if e.get("cause") in causes else "", "branches": branches, "occurrences": len(occ),
             "inherited": e.get("inherited_from") or "",
             **({"suggested": e["suggested"]} if e.get("suggested") else {}),
             "last_seen": max(o["date"] for o in occ),
             "jobs": [{"url": job_url(o["run_id"], o["job_id"], o.get("project")), "branch": o["branch"], "date": o["date"],
                       "job": o["job"], "excerpt": o["excerpt"][:160]}
                      for o in sorted(occ, key=lambda o: (o["date"], o["run_id"], o["job_id"]), reverse=True)]}
            for fname, e, cls, branches, occ in sorted(index, key=lambda x: (-len(x[4]), x[0]))]
    write_records(os.path.join(outdir, "candidates.json"), recs)
    # The rest of the backlog for the board's other groups (not fixer targets, no brief file): the 3 latest jobs only.
    listed = {x[0] for x in items}
    others = []
    for eid in sorted(backlog):
        e = backlog[eid]
        occ = sorted(e["occurrences"], key=lambda o: (o["date"], o["run_id"], o["job_id"]), reverse=True)
        if eid in listed or not occ:
            continue
        others.append({"repo": REPO, "test": e["key"], "sig": e["sig"], "kind": e["kind"],
                       "group": board_group(e, causes, skip, cutoff),
                       "cause": e["cause"] if e.get("cause") in causes else "",
                       "class": e.get("classification_override") or e["classification"], "status": e.get("status", "new"),
                       "board": effective_board(e, causes), "reason": e.get("reason") or "", "notes": (e.get("notes") or "")[:400],
                       "inherited": e.get("inherited_from") or "",
                       **({"suggested": e["suggested"]} if e.get("suggested") else {}),
                       "fixed_pr": (e.get("fixed_by") or {}).get("pr") or 0,
                       **fixed_url(e, scan),
                       "branches": sorted({o["branch"] for o in occ}, key=lambda b: (branch_version(b), b)),
                       "occurrences": len(occ), "first_seen": occ[-1]["date"], "last_seen": occ[0]["date"],
                       "jobs": [{"url": job_url(o["run_id"], o["job_id"], o.get("project")), "branch": o["branch"], "date": o["date"],
                                 "job": o["job"], "excerpt": o["excerpt"][:160]} for o in occ[:3]]})
    others.sort(key=lambda r: (-r["occurrences"], r["test"], r["sig"]))
    write_records(os.path.join(outdir, "others.json"), others)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    groups = cause_groups(recs + others, causes, *fixer_template(),
                          state_dir=os.path.relpath(os.path.abspath(args.dir), root).replace(os.sep, "/"))
    write_records(os.path.join(outdir, "groups.json"), groups)
    print(f"candidates: {len(index)} files in {outdir}, {len(noise)} not listed (single branch), "
          f"{len(others)} other backlog entries in others.json, {len(groups)} cards in groups.json", file=sys.stderr)


def fixed_url(e, scan):
    """{"fixed_url"} of an entry fixed on GitLab: fixed_by.pr is an issue number there (commit titles name the issue), so
    its address is scan.json `tracker.issue`. {} on GitHub, where the page makes the pull request's address."""
    pr, issue = (e.get("fixed_by") or {}).get("pr"), (scan.get("tracker") or {}).get("issue")
    return {"fixed_url": issue.replace("{number}", str(pr)) if issue else ""} if on_gitlab() and pr else {}


BOARD_FILES = ("candidates.json", "others.json", "groups.json")


def write_records(path, recs):
    with open(path, "w", encoding="utf-8") as f:
        f.write("[\n" + ",\n".join(json.dumps(r, ensure_ascii=False, sort_keys=True) for r in recs) + "\n]\n")


def build_provenance(dirs, here=None):
    """(commit, dirty) of the scanned state dirs: HEAD of the script's repository, and "true" when a tracked or
    untracked file under the dirs differs from it ("unknown" when git cannot tell, e.g. a dir outside the repo)."""
    here = here or os.path.dirname(os.path.abspath(__file__))
    def git(*a):
        r = subprocess.run(["git", "-C", here, *a], capture_output=True, text=True)
        return r.stdout if r.returncode == 0 else None
    commit = (git("rev-parse", "HEAD") or "").strip()
    status = git("status", "--porcelain", "--untracked-files=all", "--", *[os.path.abspath(d) for d in dirs])
    return commit, "unknown" if status is None else "true" if status.strip() else "false"


def merge_across_dirs(files, order, sources):
    """One record of the site per repo + test + sig over the state dirs (pr/ and symfony/ both scan symfony/symfony):
    the copies of a signature become one record, kept in the file of its primary copy, with `dirs` (primary first),
    occurrences summed, first/last seen and branches over all copies, and their jobs (the 3 latest in others.json).
    Primary: a copy from a directory another inherits decisions from (`sources`), then one a triage looked at
    (group other than todo), then the first in `order`. When the primary is not fixed, a copy its own directory marks
    fixed stays in `dirs` but its failures, dates, branches and jobs do not count: they predate that fix. Cards (groups.json) of one repo and one board record, or one
    cause slug, become one card over all their members, and every card's failures are its members' merged
    occurrences, so the fixer gate counts every directory. `files`: file name -> rows, each with its `dir`."""
    def rank(r):
        return (0 if r["dir"] in sources else 1, 0 if (r.get("group") or [""])[0] != "todo" else 1, order.index(r["dir"]))
    copies = {}
    for n in ("candidates.json", "others.json"):
        for r in files[n]:
            copies.setdefault((r.get("repo") or "", r["test"], r["sig"]), []).append((n, r))
    out, merged_of = {"candidates.json": [], "others.json": []}, {}
    for n in ("candidates.json", "others.json"):
        for r in files[n]:
            k = (r.get("repo") or "", r["test"], r["sig"])
            pn, prim = min(copies[k], key=lambda x: rank(x[1]))
            if r is not prim:
                continue
            if len(copies[k]) == 1:
                out[n].append(r)
                merged_of[k] = r
                continue
            allc = [prim] + sorted((c for _, c in copies[k] if c is not prim), key=lambda c: order.index(c["dir"]))
            dirs_ = [c["dir"] for c in allc]
            if prim.get("group") != ["others", "fixed"]:
                allc = [c for c in allc if c.get("group") != ["others", "fixed"]]
            m = dict(prim, dirs=dirs_, occurrences=sum(int(c.get("occurrences") or 0) for c in allc),
                     last_seen=max(c.get("last_seen") or "" for c in allc),
                     branches=sorted({b for c in allc for b in c.get("branches") or []}, key=lambda b: (branch_version(b), b)))
            firsts = [c["first_seen"] for c in allc if c.get("first_seen")]
            if firsts:
                m["first_seen"] = min(firsts)
            jobs = sorted((j for c in allc for j in c.get("jobs") or []),
                          key=lambda j: (j.get("date") or "", j.get("url") or ""), reverse=True)
            m["jobs"] = jobs if pn == "candidates.json" else jobs[:3]
            out[pn].append(m)
            merged_of[k] = m
    repo_of = {}
    for rows in out.values():
        for r in rows:
            for d in r.get("dirs") or [r["dir"]]:
                repo_of.setdefault(d, r.get("repo") or "")
    def card_key(c):
        return (repo_of.get(c["dir"], c["dir"]), c.get("board") or "cause:" + c["id"].split("/", 1)[-1])
    cards = {}
    for c in files["groups.json"]:
        cards.setdefault(card_key(c), []).append(c)
    groups = []
    for c in files["groups.json"]:
        same = cards[card_key(c)]
        prim = min(same, key=lambda x: (0 if x["dir"] in sources else 1, order.index(x["dir"])))
        if c is not prim:
            continue
        g = dict(c)
        members = sorted({x for s_ in same for x in s_.get("members") or []})
        repo = repo_of.get(c["dir"], "")
        found = [merged_of[(repo, *x.rsplit("#", 1))] for x in members if (repo, *x.rsplit("#", 1)) in merged_of]
        uniq = list({id(r): r for r in found}.values())
        g.update(members=members, entries=len(members), last_seen=max(s_.get("last_seen") or "" for s_ in same),
                 branches=sorted({b for s_ in same for b in s_.get("branches") or []}, key=lambda b: (branch_version(b), b)),
                 failures=sum(int(r.get("occurrences") or 0) for r in uniq) if uniq else sum(int(s_.get("failures") or 0) for s_ in same))
        if len(same) > 1:
            g["dirs"] = [prim["dir"]] + sorted((s_["dir"] for s_ in same if s_ is not prim), key=order.index)
        if (g.get("group") or [""])[0] == "ci":
            g["group"] = ["ci", ci_state(g)]  # a member of another dir may have failed after the verdict
        groups.append(g)
    sort_cards(groups)
    return {**out, "groups.json": groups}


BOARD_DROPPED = ("branches", "file", "cause", "kind")  # the site does not read them (branch_count stays)


def board_row(r):
    """A row without the fields no reader uses, `branches` kept as its length `branch_count`."""
    return {**{k: v for k, v in r.items() if k not in BOARD_DROPPED},
            **({"branch_count": len(r["branches"])} if "branches" in r else {})}


def board_merge(dirs):
    """The out/candidates files of the state dirs, merged into one set (merge_across_dirs), and the others/realsig
    records apart, as each dir lists them (not merged): ({file name: rows}, [real bug records]). Each record and card
    gets `dir`, the directory's name; a card's `id` becomes `<dir>/<id>`."""
    merged, real = {n: [] for n in BOARD_FILES}, []
    for d in dirs:
        name = os.path.basename(os.path.normpath(d))
        src = os.path.join(d, "out", "candidates")
        missing = [n for n in BOARD_FILES if not os.path.isfile(os.path.join(src, n))]
        if missing:
            sys.exit(f"pages: {d} has no out/candidates/{', '.join(missing)}: run "
                     f"`python3 flaky_scan.py --dir {d} all` first")
        for n in BOARD_FILES:
            for r in jload(os.path.join(src, n), []) or []:
                r = dict(r, dir=name)
                if n == "others.json" and r.get("group") == ["others", "realsig"]:
                    real.append(r)
                    continue
                if n == "groups.json":
                    r["id"] = f"{name}/{r['id']}"
                merged[n].append(r)
    names = [os.path.basename(os.path.normpath(d)) for d in dirs]
    sources = {(jload(os.path.join(d, "scan.json"), {}) or {}).get("inherit_decisions_from") or "" for d in dirs} - {""}
    return merge_across_dirs(merged, names, sources), real


def realsig_counts(rows):
    """{(dir, repo): number of real bug records}, dirs in the order of the rows."""
    n = {}
    for r in rows:
        k = (r["dir"], r.get("repo") or "")
        n[k] = n.get(k, 0) + 1
    return n


PR_REF = re.compile(r"^[\w.-]+/[\w.-]+#[1-9]\d*$"  # owner/repo#123, or the address of a GitLab merge request
                    r"|^https://[\w-]+(?:\.[\w-]+)+/[\w./-]+/-/merge_requests/[1-9]\d*$")
# What the public site never holds: a claude.ai address (board, artifact, session), a session or scheduled-task id, a token.
PRIVATE_TEXT = re.compile(r"claude\.ai/|\bsession_01[A-Za-z0-9]{20,}|\b(?:cse|trig)_[A-Za-z0-9]{10,}|\blocal_[0-9a-f]{8}-"
                          r"|\bgh[pousr]_[A-Za-z0-9]{36}|\bgithub_pat_[A-Za-z0-9_]{20,}|\bsk-ant-[A-Za-z0-9-]{10,}")
PAGE_FILES = ("index.html", "candidates.js", "style.css", "icon.svg")  # board/pages/, copied with the marks replaced
BUILD_MARK = "__BUILD__"  # by the commit
ICON_MARKS = {"light": "__ICON_LIGHT__", "dark": "__ICON_DARK__"}  # by the tab icon's colours, on a light and a dark tab
ICON_DEFAULT = {"light": "#4a4f5a", "dark": "#d5d8de"}  # neutral grey


def private_texts(x, where=""):
    """(place, text found) for each string of a JSON value, or of a text, that PRIVATE_TEXT matches. The strings are read
    decoded: in the JSON text, a line break is the two characters \\n, and that n would hide an id right after it."""
    if isinstance(x, str):
        return [(where, m.group(0)) for m in PRIVATE_TEXT.finditer(x)]
    items = x.items() if isinstance(x, dict) else enumerate(x) if isinstance(x, (list, tuple)) else ()
    return [hit for k, v in items for hit in private_texts(v, f"{where}/{k}") + (private_texts(k, where) if isinstance(k, str) else [])]


def pull_requests(path):
    """pull-requests.json, {board id: "owner/repo#123" or a GitLab merge request's address}: the pull request opened for a
    board record. No file: none."""
    prs = jload(path, {}) or {}
    bad = sorted(k for k, v in prs.items() if not BOARD_ID.match(k) or not isinstance(v, str) or not PR_REF.match(v))
    if bad:
        sys.exit(f"{path}: not a board id with an \"owner/repo#123\" pull request or a merge request address: {', '.join(bad)}")
    return prs


def icon_colors(path):
    """site.json, {"icon": {"light": "#rrggbb", "dark": "#rrggbb"}}: the colours of the site's tab icon. No file:
    ICON_DEFAULT."""
    x = jload(path, {"icon": ICON_DEFAULT})
    icon = x["icon"] if isinstance(x, dict) and set(x) == {"icon"} else None
    if not isinstance(icon, dict) or set(icon) != set(ICON_MARKS) or not all(
            isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", v) for v in icon.values()):
        sys.exit(f'{path}: not {{"icon": {{"light": "#rrggbb", "dark": "#rrggbb"}}}}')
    return icon


def fix_states(path):
    """fix-states.json, {"read_on": day, "states": {board id: a STAGE_STATES value}}: the board's stages, coarse, as the last
    `fix-states` read them. No file: none."""
    x = jload(path, {}) or {}
    states = x.get("states") or {}
    bad = sorted(k for k, v in states.items() if not BOARD_ID.match(k) or v not in STAGE_STATES.values())
    if bad or states and not re.fullmatch(r"\d{4}-\d\d-\d\d", str(x.get("read_on"))):
        sys.exit(f"{path}: not {{read_on: day, states: {{board id: state}}}}: {', '.join(bad) or 'read_on'}")
    return {"read_on": x.get("read_on") or "", "states": states}


def site_group(r, prs, states):
    """[group, subgroup] of a merged row or card on the site: its own, or its part of a SITE_SPLITS pair. A record that `states`
    does not hold, or holds from before its pull request, goes by the pull request. A fixed entry is ours when the pull
    request that fixed it is one of ours; the record decides only where that number is none (no number, or a GitLab issue's)."""
    pair, board = tuple(r["group"]), r.get("board") or ""
    state = states.get(board, "")
    if pair == ("board", ""):
        if state in ("", "wip"):
            return ["board", "open" if board in prs else "wip"]
        if state in ("already-fixed", "dropped") or state == "closed" and board not in prs:
            return ["board", "release"]
        return ["board", state]
    if pair == ("others", "fixed"):
        if r.get("fixed_pr") and "fixed_url" not in r:
            here = f"{r.get('repo')}#{r['fixed_pr']}".lower() in {x.lower() for x in prs.values()}
        else:
            here = state == "merged"
        return ["others", "fixed-here" if here else "fixed-elsewhere"]
    return list(r["group"])


def tracked_state_dirs(here):
    """The state directories next to the script whose scan.json git tracks (selftest/configs/ is deeper, so not one)."""
    r = subprocess.run(["git", "-C", here, "ls-files", "-z", "--", ":(glob)*/scan.json"], capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"pages: git cannot list the scan directories: {r.stderr.strip()}")
    return sorted(os.path.join(here, os.path.dirname(f)) for f in r.stdout.split("\0") if f)


def cmd_pages(args, here=None):
    """The Candidates site in --out: the page (board/pages/) and, under data/, candidates.json, others.json, groups.json
    ({"meta": {...}, "rows": [...]}, the merged rows of board_merge), realsig.json (the real bug records, trimmed, latest job only) and
    pipe.json (the `pipe` counts per directory). Built from the tracked state directories, which must have no uncommitted
    change; manual.json is never written. Nothing is written when a text matches PRIVATE_TEXT."""
    here = here or os.path.dirname(os.path.abspath(__file__))
    page_dir = os.path.join(here, "..", "board", "pages")
    dirs = tracked_state_dirs(here)
    if not dirs:
        sys.exit(f"pages: no tracked scan directory under {here}: the site is built in an analysis repository")
    commit, dirty = build_provenance(dirs, here)
    if dirty != "false":
        status = subprocess.run(["git", "-C", here, "status", "--porcelain", "--untracked-files=all", "--", *dirs],
                                capture_output=True, text=True).stdout
        sys.exit(f"pages: the scan directories differ from the commit: commit or set aside these files first\n{status}")
    prs, fixes = pull_requests(os.path.join(here, "pull-requests.json")), fix_states(os.path.join(here, "fix-states.json"))
    marks = {BUILD_MARK: commit, **{ICON_MARKS[k]: v for k, v in icon_colors(os.path.join(here, "site.json")).items()}}
    pipe = []
    for d in with_progress("pages: scan directories", dirs):
        _ACTIVE_STEPS[-1].note = os.path.basename(d)
        a = argparse.Namespace(dir=d, repo=None, kb=None, keep_inputs=True)
        load_repo_config(a)
        cmd_classify(a)
        a.classified = True
        cmd_candidates(a)
        pipe.append({"dir": os.path.basename(d), "repo": REPO, **pipe_counts(a)})
    merged, real = board_merge(dirs)
    head = subprocess.run(["git", "-C", here, "symbolic-ref", "--short", "-q", "HEAD"], capture_output=True, text=True)
    slug = os.environ.get("GITHUB_REPOSITORY", "")
    meta = {"commit": commit, "branch": head.stdout.strip(), "built": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "repository": f"https://github.com/{slug}" if re.fullmatch(r"[\w.-]+/[\w.-]+", slug) else ""}
    data = {}
    for n in BOARD_FILES:
        rows = [board_row(r) for r in merged[n]]
        for r in rows:
            if n == "groups.json":
                r["card_id"] = r.pop("id")
            r["group"] = site_group(r, prs, fixes["states"])
            if r.get("board") in prs:
                r["pr"] = prs[r["board"]]
        data[n] = {"meta": dict(meta, records=len(rows)), "rows": rows}
    data["groups.json"]["meta"]["states_read_on"] = fixes["read_on"]
    data["others.json"]["meta"].update(realsig=len(real), realsig_by_dir=[
        {"dir": k[0], "repo": k[1], "entries": v} for k, v in realsig_counts(real).items()])
    data["realsig.json"] = {"meta": dict(meta, records=len(real)),
                            "rows": [{k: v for k, v in dict(board_row(r), jobs=(r.get("jobs") or [])[:1]).items()
                                      if v not in ("", 0, [])} for r in real]}
    data["pipe.json"] = {"meta": dict(meta, records=len(pipe)), "rows": pipe}
    page = {}
    for n in PAGE_FILES:
        with open(os.path.join(page_dir, n), encoding="utf-8") as f:
            page[n] = f.read()
        for mark, value in marks.items():
            page[n] = page[n].replace(mark, value)
    hits = private_texts({**data, **page})
    if hits:
        sys.exit("pages: nothing written, private text in what the site would publish: "
                 + "; ".join(f"{w.lstrip('/')}: {t[:12]}…" for w, t in hits[:10]))
    os.makedirs(os.path.join(args.out, "data"), exist_ok=True)
    for n, text in page.items():
        with open(os.path.join(args.out, n), "w", encoding="utf-8") as f:
            f.write(text)
    for n, d in data.items():
        with open(os.path.join(args.out, "data", n), "w", encoding="utf-8") as f:
            f.write('{"meta": ' + json.dumps(d["meta"], ensure_ascii=False) + ',\n"rows": [\n' + ",\n".join(
                json.dumps(r, ensure_ascii=False, sort_keys=True, separators=(",", ":")) for r in d["rows"]) + "\n]}\n")
        print(f"{os.path.join(args.out, 'data', n)}: {len(d['rows'])} rows", file=sys.stderr)


PENDING_FAILURES = 2  # a cause with fewer failures is not pending: the fixer gate's minimum (PROTOCOL.md section 1)


def pending_work(merged):
    """{directory: count} of what waits for someone in the merged rows of board_merge, under the directory of each row's primary
    copy: the cards with no board record and PENDING_FAILURES failures or more (a CI card unless parked), the entries to
    triage, the verdicts with no cause, and the failures back after a fix. Merged, so a cause two directories share counts once."""
    n = {}
    def add(r):
        n[r["dir"]] = n.get(r["dir"], 0) + 1
    for g in merged["groups.json"]:
        if not g["board"] and g["failures"] >= PENDING_FAILURES and g["group"] != ["ci", "parked"]:
            add(g)
    for name in ("candidates.json", "others.json"):
        for r in merged[name]:
            if r["group"] in (["todo", "ci"], ["todo", "nocause"], ["regressed", "again"]) or (
                    name == "candidates.json" and r["group"][0] == "todo"):  # others.json: the single-branch noise
                add(r)
    return n


def dir_pipe(d):
    """(directory name, repository, pipe_counts) of a state directory, its out/candidates written. Inputs are not."""
    a = argparse.Namespace(dir=d, repo=None, kb=None, keep_inputs=True)
    load_repo_config(a)
    cmd_classify(a)
    a.classified = True
    cmd_candidates(a)
    return os.path.basename(d), REPO, pipe_counts(a)


def scanned_at(scan):
    """scan.json's `scanned_at` (UTC time of the last scan), or "" when it is missing or older than `until`: a window set by
    hand (path B) leaves it behind. One day of slack: `until` is a day of the scanner's own time zone."""
    import datetime as dt
    at, until = scan.get("scanned_at") or "", scan.get("until") or ""
    if at and until and at[:10] < str(dt.date.fromisoformat(until) - dt.timedelta(days=1)):
        return ""
    return at


def utc_now():
    import datetime as dt
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def repo_pipes(dirs):
    """{repository: {to_classify, candidates, pending, at, scanned_at, dirs}} over the state directories `dirs`: the `pipe`
    field of each repository's board document. `at`: the oldest `until`; `scanned_at`: the oldest one, absent when a
    directory has none. Writes in out/ only. Four processes: each holds one directory's
    configuration, which is global."""
    from concurrent.futures import ProcessPoolExecutor
    out, repo_of = {}, {}
    with ProcessPoolExecutor(max_workers=min(4, os.cpu_count() or 1)) as pool:
        for name, repo, n in pool.map(dir_pipe, dirs):
            repo_of[name] = repo
            r = out.setdefault(repo, {"to_classify": 0, "candidates": 0, "pending": 0, "at": n["until"],
                                    "scanned_at": n["scanned_at"], "dirs": []})
            r["to_classify"] += n["to_classify"]
            r["candidates"] += n["candidates"]
            r["at"] = min(r["at"], n["until"])
            r["scanned_at"] = min(r["scanned_at"], n["scanned_at"])  # "" when one has none
            r["dirs"].append(name)
    for d, k in pending_work(board_merge(dirs)[0]).items():
        out[repo_of[d]]["pending"] += k
    for r in out.values():
        if not r["scanned_at"]:
            del r["scanned_at"]
    return out


def pipe_counts(args):
    """out/backlog.json -> {to_classify, candidates, until, scanned_at}: what waits for a triage in this state dir (the site's Scans table;
    the board reads repo_pipes). Counted among the entries `candidates` lists (same scopes and single-branch noise filter),
    with no board record: to_classify = class unknown and status new; candidates = class flaky, status new or regressed."""
    ensure_out(args)
    backlog = jload(outp(args, "backlog.json"), {}) or {}
    causes = load_causes(args)
    scan = jload(p(args, "scan.json"), {}) or {}
    skip = tuple(scan.get("out_of_scope_branches", []))
    cutoff = watch_cutoff(scan)
    items = [(eid, e, scope, occ, None) for eid, e in sorted(backlog.items())
             for scope, occ in candidate_scopes(e, skip, cutoff)]
    maintained = re.compile(CFG.get("maintained_branches_regex") or (
        "^(" + "|".join(re.escape(b) for b in scan["maintained_branches"]) + ")$" if scan.get("maintained_branches")
        else DEFAULT_MAINTAINED))
    noise = single_branch_noise(items, passed_ids(load_ledger(args)),
                                int(scan.get("candidate_min_branches") or 0), maintained)
    listed = {eid for eid, e, scope, occ, _ in items if (eid, scope) not in noise}
    n = {"to_classify": 0, "candidates": 0}
    for eid in listed:
        e = backlog[eid]
        cls, status = e.get("classification_override") or e["classification"], e.get("status", "new")
        if effective_board(e, causes):
            continue
        if cls == "unknown" and status == "new":
            n["to_classify"] += 1
        elif cls in TEST_CLASSES and status in ("new", "regressed"):
            n["candidates"] += 1
    return {**n, "until": scan.get("until") or "", "scanned_at": scanned_at(scan)}


def cmd_pipe(args):
    if args.all:
        dirs = tracked_state_dirs(os.path.dirname(os.path.abspath(__file__)))
        for repo, r in sorted(repo_pipes(dirs).items()):
            print(json.dumps({"repo": repo, **r}))
    else:
        print(json.dumps(pipe_counts(args), sort_keys=True))


def cmd_all(args):
    cmd_parse(args)
    cmd_classify(args)
    cmd_report(args)
    cmd_candidates(args)


def set_scan_value(path, key, value):
    """Write one top-level string value of scan.json and leave every other byte of the file as it is (a hand-kept
    layout survives); a missing key is added before the closing brace. Stops when the text and its JSON disagree."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    want = {**json.loads(text), key: value}
    rx = re.compile(r'(\n\s*"' + re.escape(key) + r'"\s*:\s*)"[^"\\]*"')
    hits = rx.findall(text)
    if len(hits) > 1:
        sys.exit(f"{path}: {key!r} appears {len(hits)} times: not written")
    if hits:
        new = rx.sub(lambda m: m.group(1) + json.dumps(value), text)
    elif key in json.loads(text):  # on one line, or not a string: adding it would leave two
        sys.exit(f"{path}: {key!r} is there but not on its own line with a string value: set it by hand")
    else:
        i = text.rstrip().rfind("}")
        m = re.search(r'\n(\s*)"', text)
        body = text[:i].rstrip()
        new = (body + ("" if body.endswith("{") else ",") + f'\n{m.group(1) if m else " "}"{key}": {json.dumps(value)}\n'
               + text[i:])
    if json.loads(new) != want:
        sys.exit(f"{path}: could not set {key!r} without changing other values: not written")
    with open(path, "w", encoding="utf-8") as f:
        f.write(new)


def missing_failed_runs(args, window):
    """Failed runs created in `window` that neither runs.jsonl nor cache/runs/ holds: what the last collect missed."""
    ledger, n = load_ledger(args), 0
    for wf in args.workflows:
        for event in args.events:
            n += sum(1 for r in failed_runs(args, wf, event, window)
                     if r["id"] not in ledger and not os.path.exists(p(args, "cache", "runs", f"{r['id']}.json")))
    return n


SCAN_MARK = "scan start "  # cache/collect-progress.log: scan-report counts the fetch errors after the last one


def cmd_scan(args):
    """The scan recipe, in order: collect (failed runs), collect --all-runs and --reruns over an overlap window before the
    previous scan.json `until` (a re-run keeps its run's creation date), all, resolve --full-logs (after `all`, so the
    unattributed jobs of the new runs are in failures.jsonl), all, link --quick, all. Only `until` and `scanned_at` (and `since` on a
    first scan) are written into scan.json, the file's layout kept."""
    import datetime as dt
    scan_path = p(args, "scan.json")
    scan = jload(scan_path, {}) or {}
    prev = args.since or scan.get("until")
    if not prev:
        sys.exit("scan: scan.json has no `until` (a first scan): give --since")
    if bool(args.archive_month) != bool(args.archive_dir):
        sys.exit("scan: --archive-month and --archive-dir go together")
    if args.archive_month:
        archive_dest(args.archive_month, args.archive_dir)  # before the scan, not after an hour of it
        archived_members(archive_path(args, args.archive_month, args.archive_dir))
    if args.until < prev:
        sys.exit(f"scan: --until {args.until} is before the start {prev}")
    overlap = str(dt.date.fromisoformat(prev) - dt.timedelta(days=args.overlap)) if scan.get("until") else prev
    if scan.get("since"):
        overlap = max(overlap, scan["since"])
    base = {**vars(args), "branches": [], "refresh": False, "force": False, "all_runs": False, "reruns": False,
            "workflows": scan.get("workflows") or WORKFLOWS, "events": scan.get("events") or ["push"]}
    if on_gitlab():  # one listing tells every new or changed pipeline: the overlap is always read
        base["skip_branches"] = scan.get("out_of_scope_branches") or []
    before = str(dt.date.fromisoformat(prev) - dt.timedelta(days=1))
    missing = (missing_failed_runs(argparse.Namespace(**base), f"{overlap}..{before}")
               if overlap <= before and not on_gitlab() else 0)
    start = overlap if missing or on_gitlab() else prev
    if on_gitlab():
        print(f"scan: pipelines created from {overlap} to {args.until}, the new ones and those a retry changed", file=sys.stderr)
    else:
        print(f"scan: {missing} failed runs of {overlap}..{before} in neither runs.jsonl nor cache/runs/; failed runs from "
          f"{start}, all-runs and re-runs from {overlap}, to {args.until}", file=sys.stderr)
    progress(args, f"{SCAN_MARK}{start}..{args.until}, overlap from {overlap}")
    steps = [("collect", cmd_collect, {"since": start, "until": args.until}),
             ("collect --all-runs", cmd_collect, {"since": overlap, "until": args.until, "all_runs": True}),
             ("collect --reruns", cmd_collect, {"since": overlap, "until": args.until, "reruns": True})]
    for label, fn, extra in steps[:2] if on_gitlab() else steps:
        print(f"scan: {label} {extra['since']}..{extra['until']}", file=sys.stderr)
        with RunStep(f"scan: {label}"):
            fn(argparse.Namespace(**{**base, **extra}))
    if not scan.get("since"):
        set_scan_value(scan_path, "since", start)
    set_scan_value(scan_path, "until", max(args.until, scan.get("until") or ""))
    set_scan_value(scan_path, "scanned_at", utc_now())
    plain = {**vars(args), "kb": args.kb, "full": False}
    resolve = {**plain, "log_urls": None, "jobs": None, "no_gh": False, "refetch": False, "full_logs": True,
               "parallel": args.jobs}
    link = {**plain, "classes": list(LINK_CLASSES), "refresh": False, "quick": True, "match": None, "sleep": None,
            "all_entries": False, "dry_run": False}
    after = (("all", cmd_all, plain), ("resolve --full-logs", cmd_resolve, resolve), ("all", cmd_all, plain),
             ("link --quick", cmd_link, link), ("all", cmd_all, plain))
    for label, fn, ns in after[2:] if on_gitlab() else after:
        print(f"scan: {label}", file=sys.stderr)
        with RunStep(f"scan: {label}"):
            fn(argparse.Namespace(**ns))
    if args.extract:
        print("scan: extract", file=sys.stderr)
        cmd_extract(argparse.Namespace(**{**plain, "refresh": False}))
    if args.archive_month:
        archive_logs(args, args.archive_month, args.archive_dir)


# ---------------------------------------------------------------- rebuild-check
REBUILD_INPUTS = ("failures.jsonl", "runs.jsonl", "allruns.jsonl", "scan.json", "manual.json")


def rebuild_diff(src, from_cache=False):
    """Rebuild backlog.json of state directory `src` from its inputs only, in an empty temp dir: parse (no cache)
    + classify, no --repo. Return the ids that differ from src/out/backlog.json, plus
    "manual.json: <id>" for each manual.json id with no failures.jsonl record.
    from_cache: the parse reads src/cache and is strict (see cmd_parse), and the list starts with the
    failures.jsonl records and runs.jsonl rows that only one side has ("<file> committed only: …" / "rebuilt only")."""
    import shutil
    import tempfile

    def lines(dir_, name):
        ns_ = argparse.Namespace(dir=dir_)
        rows = load_failures(ns_) if name == "failures.jsonl" else load_ledger(ns_).values()
        return {json.dumps(r, sort_keys=True, ensure_ascii=False) for r in rows}
    with tempfile.TemporaryDirectory() as root:
        tmp = os.path.join(root, os.path.basename(os.path.normpath(src)))
        os.makedirs(tmp)
        sib = sibling_dir(argparse.Namespace(dir=src))
        if sib:
            os.makedirs(os.path.join(root, os.path.basename(sib)), exist_ok=True)
            for name in ("manual.json", "causes.json"):
                if os.path.exists(os.path.join(sib, name)):
                    shutil.copy(os.path.join(sib, name), os.path.join(root, os.path.basename(sib)))
        for name in REBUILD_INPUTS:
            if os.path.exists(os.path.join(src, name)):
                shutil.copy(os.path.join(src, name), tmp)
        if from_cache:
            os.symlink(os.path.join(src, "cache"), os.path.join(tmp, "cache"))  # parse and classify only read it
        ns = argparse.Namespace(dir=tmp, repo=None, strict=from_cache, full=True, parse_cache=False)
        cmd_parse(ns)
        cmd_classify(ns)
        new = jload(os.path.join(tmp, "out", "backlog.json"), {}) or {}
        recorded = {entry_id(r) for r in load_failures(ns)}  # broken runs leave some out of the backlog
        files = []
        for name, label in (("failures.jsonl", lambda r: f"job {r['job_id']} {r['key']}#{r['sig']}"),
                            ("runs.jsonl", lambda r: f"run {r['run_id']}")) if from_cache else ():
            was, now = lines(src, name), lines(tmp, name)
            files += sorted(f"{name} {side}: {label(json.loads(l))}"
                            for side, only in (("committed only", was - now), ("rebuilt only", now - was)) for l in only)
    old = jload(os.path.join(src, "out", "backlog.json"), {}) or {}
    manual = jload(os.path.join(src, "manual.json"), {}) or {}

    def dump(e):
        return json.dumps(e, indent=1, sort_keys=True, ensure_ascii=False)
    return (files + sorted(i for i in set(old) | set(new) if dump(old.get(i)) != dump(new.get(i)))
            + [f"manual.json: {i}" for i in sorted(set(manual) - set(new) - recorded)])


def cmd_rebuild_check(args):
    """Is out/backlog.json what failures/runs/allruns.jsonl + scan.json + manual.json alone give? Prints differing ids.
    --from-cache: are failures.jsonl and runs.jsonl also what today's parser gives from the cached job logs?"""
    missing = [n for n in ("scan.json", "failures.jsonl", "manual.json") if not os.path.exists(p(args, n))]
    if missing:
        raise SystemExit(f"rebuild-check {args.dir}: missing {', '.join(missing)}")
    scope = ""
    if args.from_cache:
        jobs = {r["job_id"] for r in load_failures(args)}
        tails = {j for j in jobs if (jload(p(args, "cache", "jobs", f"{j}.json"), {}) or {}).get("truncated")}
        checked = {j for j in jobs if log_file(args, j)} - tails
        if not checked:
            raise SystemExit(f"rebuild-check {args.dir} --from-cache: no full job log of failures.jsonl in "
                             f"{p(args, 'cache')} (the cache is git-ignored: run it where `collect` ran)")
        rest = len(jobs) - len(checked)
        scope = f" ({len(checked)} of {len(jobs)} jobs re-parsed from the cache{f'; {rest} not checked' if rest else ''})"
    ensure_out(args, keep_inputs=True)
    ids = rebuild_diff(os.path.abspath(args.dir), args.from_cache)
    for i in ids:
        print(i)
    print(f"rebuild-check {args.dir}: {'identical' if not ids else f'{len(ids)} entries differ'}{scope}", file=sys.stderr)
    if ids:
        raise SystemExit(1)


# ---------------------------------------------------------------- scan-report
REPORT_INPUTS = REBUILD_INPUTS + ("causes.json",)


def git_show(dir_, rev, name):
    """Bytes of <dir>/<name> at `rev`, or None when the file is not in that commit."""
    r = subprocess.run(["git", "-C", dir_, "show", f"{rev}:./{name}"], capture_output=True)
    return r.stdout if r.returncode == 0 else None


def rebuilt_state(root, src, rev=None):
    """Copy the inputs of state dir `src` (at git `rev`, else as on disk) into root/<name>, the sibling's decisions
    beside it, then parse (no cache), classify and candidates there. Returns the copy's path."""
    def read(dir_, name):
        if rev:
            return git_show(dir_, rev, name)
        path = os.path.join(dir_, name)
        return open(path, "rb").read() if os.path.exists(path) else None
    sib = sibling_dir(argparse.Namespace(dir=src))
    for dir_, names in ((src, REPORT_INPUTS), (sib, ("manual.json", "causes.json"))):
        if not dir_:
            continue
        dest = os.path.join(root, os.path.basename(os.path.normpath(dir_)))
        os.makedirs(dest, exist_ok=True)
        for name in names:
            data = read(dir_, name)
            if data is not None:
                with open(os.path.join(dest, name), "wb") as f:
                    f.write(data)
    tmp = os.path.join(root, os.path.basename(os.path.normpath(src)))
    if not os.path.exists(os.path.join(tmp, "scan.json")):
        with open(os.path.join(tmp, "scan.json"), "w", encoding="utf-8") as f:
            f.write("{}\n")
    ns = argparse.Namespace(dir=tmp, repo=None, strict=False, full=True, parse_cache=False, kb=None)
    load_repo_config(ns)
    cmd_parse(ns)
    cmd_classify(ns)
    cmd_report(ns)
    cmd_candidates(ns)
    return tmp


def record_lines(read):
    """Second source of the failure records, from the state dir's own files (`read(name)` -> bytes or None: at a commit
    or on disk), not from the rebuilt copy: each failure line, per job id, joined by hand with its job line and its
    runs.jsonl row (RUN_FIELDS), as text; a whole-record line (older layout) counts as itself."""
    def lines(name):
        return [json.loads(l) for l in (read(name) or b"").decode("utf-8").splitlines() if l.strip()]
    runs = {r["run_id"]: {k: r[k] for k in RUN_FIELDS if k in r and (k != "base" or r[k])} for r in lines("runs.jsonl")}
    rows = lines("failures.jsonl")
    jobs = {o["job_id"]: o for o in rows if "jobs" not in o and "key" not in o}
    out = set()
    for o in rows:
        if "jobs" in o:
            fields = {k: v for k, v in o.items() if k != "jobs"}
            for jid in o["jobs"]:
                out.add(json.dumps([fields, jobs.get(jid), runs.get((jobs.get(jid) or {}).get("run_id"))], sort_keys=True))
        elif "key" in o:
            out.add(json.dumps(o, sort_keys=True))
    return out


def backlog_rows(d):
    """Second source of the backlog: out/BACKLOG.md (written by `report`) as {(test, sig): (class, status)}."""
    path = os.path.join(d, "out", "BACKLOG.md")
    out = {}
    for l in (open(path, encoding="utf-8") if os.path.exists(path) else []):
        if re.match(r"\| \d+ \| ", l):
            c = [x.strip() for x in re.split(r"(?<!\\)\|", l.rstrip("\n"))[1:-1]]
            out[(c[1].strip("`"), c[2])] = (c[3].strip("*"), (c[-1].split() or [""])[0])
    return out


def month_rates(rows):
    """{YYYY-MM: (completed, green after a re-run, failed)} of allruns.jsonl rows; completed = success or failure."""
    out = {}
    for r in rows:
        if r.get("conclusion") not in ("success", "failure"):
            continue
        m = out.setdefault((r.get("created_at") or "")[:7], [0, 0, 0])
        m[0] += 1
        m[1] += r["conclusion"] == "success" and (r.get("run_attempt") or 1) > 1
        m[2] += r["conclusion"] == "failure"
    return {k: tuple(v) for k, v in sorted(out.items())}


def fetch_errors(args):
    """`collect` fetch errors since the last `scan` (cache/collect-progress.log after its last SCAN_MARK line): by HTTP
    status from the `error` lines, and the jobs those lines name that still have no cached log. None without a marker.
    The progress lines' "N errors" come from the counter that writes the `error` lines: no second count."""
    path = p(args, "cache", "collect-progress.log")
    lines = open(path, encoding="utf-8", errors="replace").read().splitlines() if os.path.exists(path) else []
    start = max((i for i, l in enumerate(lines) if l[9:].startswith(SCAN_MARK)), default=None)
    if start is None:
        return None
    by, jobs = {}, set()
    for l in lines[start + 1:]:
        body = l[9:]
        if body.startswith("error "):
            m = re.search(r"HTTP (\d{3})|\((\d{3})\)", body)
            code = (m.group(1) or m.group(2)) if m else "no HTTP status"
            by[code] = by.get(code, 0) + 1
            j = re.match(r"error job (\d+):", body)
            if j:
                jobs.add(int(j.group(1)))
    return by, sum(1 for j in jobs if not log_file(args, j))


RESOLVE_FETCH_OK = (None, "gh api ok", "HTTP 200", "no URL and --no-gh")


def resolve_fetch_errors(args):
    """(fetch errors of the last `resolve`, from resolve.json; its jobs that have no full log in cache/, or None
    without a cache: the second count, read from the files a fetch writes), or None without resolve.json."""
    rows = jload(p(args, "resolve.json"), None)
    if rows is None:
        return None

    def full(jid):
        path = p(args, "cache", "full", f"{jid}.log")
        return (os.path.exists(path) and os.path.getsize(path) > 0) or (jload(p(args, "cache", "jobs", f"{jid}.json"), {})
                                                                         or {}).get("full")
    missing = (sum(1 for r in rows if r.get("fetch") != "no URL and --no-gh" and not full(r["job_id"]))
               if os.path.isdir(p(args, "cache", "jobs")) else None)
    return sum(1 for r in rows if r.get("fetch") not in RESOLVE_FETCH_OK), missing


def extra_workflow_reruns(args, scan, since, until):
    """{workflow: {YYYY-MM: runs green after a re-run}} of scan.json `report_workflows`, listed a week at a time, less
    when a week reaches the runs API's limit (list_runs); no log is fetched."""
    out = {}
    for wf in scan.get("report_workflows") or []:
        months = out.setdefault(wf, {})
        for week in week_slices(since, until):
            for event in scan.get("events") or ["push"]:
                for m in list_runs(wf, event, "success", week, "select(.run_attempt > 1) | .created_at[0:7]"):
                    months[m] = months.get(m, 0) + 1
    return out


def api_failed_runs(scan, since, until):
    """{run_id: {date, created_at, event, branch, base}} of the runs of scan.json `workflows` and `events` that the
    runs API lists as failed now (their latest attempt), created from `since` to `until`, a week at a time, less
    when a week reaches the runs API's limit (list_runs); `branch` as run_branch labels it, `base` None (api_bases sets
    the ones needed)."""
    out = {}
    if on_gitlab():  # `tests`: whether a test job failed in it (collect reads no other)
        return {r["id"]: {"date": r["created_at"][:10], "created_at": r["created_at"], "event": r["event"],
                          "base": r.get("base"), "branch": r["branch"], "tests": bool(gitlab_test_jobs(scan, r))}
                for r in gitlab_runs(scan, since, until) if r["conclusion"] == "failure"}
    for wf in scan.get("workflows") or []:
        for week in with_progress(f"list failed runs, {wf}, weeks", week_slices(since, until)):
            for event in scan.get("events") or ["push"]:
                for line in list_runs(wf, event, "failure", week, '[.id, .created_at, .event, .head_branch, '
                                                                  '(.head_repository.owner.login // "")] | @tsv'):
                    rid, created, ev, head, owner = (line.split("\t") + [""] * 5)[:5]
                    out[int(rid)] = {"date": created[:10], "created_at": created, "event": ev, "base": None,
                                     "branch": run_branch({"head_branch": head, "event": ev, "head_owner": owner})}
    return out


def api_bases(args, api, ledger, listed):
    """Set, as collect does (add_bases), the PR base of the pull_request runs of `api` that runs.jsonl does not hold
    and allruns.jsonl gives no base: the ones a base out of scope may explain. Returns them."""
    return add_bases(args, [a for rid, a in api.items() if a["event"] == "pull_request" and rid not in ledger
                            and not (listed.get(rid) or {}).get("base")])


FAILED_RUN_EXPECTED = ("out_of_scope_branches", "not failed in the runs API now",
                       "created after the last run allruns.jsonl lists", "no failed test job")


def failed_runs_by_day(api, ledger, listed, scan, since, until):
    """Report lines: per UTC day of since..until, the failed runs `api` lists (api_failed_runs) against the runs.jsonl
    rows of conclusion failure of the same workflows and events, each difference named by run. Expected differences:
    a branch out of scope (collect skips it), a run re-run green since `collect` (the API reports its latest attempt)
    and a run created after the last one allruns.jsonl lists; any other is a gap of the collect."""
    wfs, evs = set(scan.get("workflows") or []), set(scan.get("events") or (GITLAB_EVENTS if on_gitlab() else ["push"]))
    skip = scan.get("out_of_scope_branches") or []
    mine = {rid for rid, r in ledger.items() if r.get("conclusion") == "failure" and (on_gitlab() or r.get("workflow") in wfs)
            and r.get("event") in evs and since <= (r.get("date") or "")[:10] <= until}
    last_listed = max((r.get("created_at") or "" for r in listed.values()), default="")

    def why(rid):
        a, own = api.get(rid), listed.get(rid) or {}
        if a is None:
            return "not failed in the runs API now"
        if out_of_scope(skip, a["branch"], a.get("base") or own.get("base")):
            return "out_of_scope_branches"
        if a.get("tests") is False:
            return "no failed test job"
        if rid in ledger:
            return f"runs.jsonl conclusion {ledger[rid].get('conclusion')}"
        if not own and a.get("created_at", "") > last_listed:
            return "created after the last run allruns.jsonl lists"
        return f"in allruns.jsonl ({own.get('conclusion')}), no runs.jsonl row" if own else "not in allruns.jsonl"
    days = {}
    for rid, a in api.items():
        days.setdefault(a["date"], (set(), set()))[0].add(rid)
    for rid in mine:
        days.setdefault(ledger[rid]["date"][:10], (set(), set()))[1].add(rid)
    rows, unexplained = [], 0
    for d in sorted(days):
        a, m = days[d]
        if a == m:
            continue
        reasons = {}
        for rid in sorted(a ^ m):
            reasons.setdefault(why(rid), []).append(rid)
        unexplained += sum(len(v) for k, v in reasons.items() if k not in FAILED_RUN_EXPECTED)
        rows.append(f"| {d} | {len(a)} | {len(m)} | " + "; ".join(
            f"{'API' if v[0] in a else 'runs.jsonl'} only, {k}: {len(v)} ({', '.join(map(str, v[:3]))}{' ...' if len(v) > 3 else ''})"
            for k, v in sorted(reasons.items())) + " |")
    verdict = ("agree: every difference is expected" if not unexplained
               else f"DISAGREE: {unexplained} runs not explained, investigate before writing it down")
    out = [f"- {since}..{until}, scan.json workflows and events: runs API {len(api)} failed runs, runs.jsonl {len(mine)} "
           f"rows of conclusion failure; {len(days) - len(rows)} days agree, {len(rows)} differ ({verdict}). Second "
           "method: the runs API queried now; expected differences are a branch in out_of_scope_branches, a run "
           "re-run green since `collect` and a run created after the last one allruns.jsonl lists."]
    if rows:
        out += ["| day | runs API | runs.jsonl | differences |", "|---|---|---|---|"] + rows
    return out


def cmd_scan_report(args):
    """The totals of a SCAN-<date>.md, each with a second count: the state dir as it is against `--base` (default HEAD).
    Both sides are rebuilt from their inputs alone in a temp dir (no --repo), so the backlog and candidate counts are
    like for like. In the state dir only the git-ignored out/ is written, when stale (rebuild-check reads it), never
    an input, manual.json or out/STAMP; the runs API count adds PR lookups to cache/prs/, as collect does."""
    import tempfile
    src = os.path.abspath(args.dir)
    rev = args.base
    scan = jload(p(args, "scan.json"), {}) or {}
    out = [f"## Totals (against {rev}; each count, then its second method)"]

    def agree(ok):
        return "agree" if ok else "DISAGREE: investigate before writing it down"
    for name, idf in (("runs.jsonl", "run_id"), ("allruns.jsonl", "run_id")):
        old_b, new_b = git_show(src, rev, name) or b"", open(p(args, name), "rb").read() if os.path.exists(p(args, name)) else b""
        old = {json.loads(l)[idf]: l for l in old_b.decode().splitlines() if l.strip()}
        new = {json.loads(l)[idf]: l for l in new_b.decode().splitlines() if l.strip()}
        added, lost = sorted(set(new) - set(old)), sorted(set(old) - set(new))
        changed = sorted(i for i in set(old) & set(new) if old[i] != new[i])
        plus = len(set(new_b.decode().splitlines()) - set(old_b.decode().splitlines()) - {""})
        minus = len(set(old_b.decode().splitlines()) - set(new_b.decode().splitlines()) - {""})
        out.append(f"- `{name}`: {len(old)} -> {len(new)} rows, added {len(added)}, lost {len(lost)}, changed {len(changed)}"
                   + (f" ({', '.join(map(str, changed[:5]))}{'…' if len(changed) > 5 else ''})" if changed else "")
                   + f". Duplicate-id check, not an independent count (with unique run ids it always agrees), lines only "
                     f"one side has: +{plus} -{minus} "
                     f"({agree(plus == len(added) + len(changed) and minus == len(lost) + len(changed))}).")
    with tempfile.TemporaryDirectory() as r1, tempfile.TemporaryDirectory() as r2:
        was, now = rebuilt_state(r1, src, rev), rebuilt_state(r2, src)
        load_repo_config(args)

        def recs(d):
            return {json.dumps(r, sort_keys=True, ensure_ascii=False) for r in load_failures(argparse.Namespace(dir=d))}

        ro, rn = recs(was), recs(now)
        on_disk = lambda name: open(p(args, name), "rb").read() if os.path.exists(p(args, name)) else None
        lo, ln = record_lines(lambda name: git_show(src, rev, name)), record_lines(on_disk)
        out.append(f"- Failure records: {len(ro)} -> {len(rn)}, added {len(rn - ro)}, lost {len(ro - rn)}. Second method, "
                   f"the state dir's own failures.jsonl and runs.jsonl lines (at {rev}, on disk), joined by hand: "
                   f"{len(lo)} -> {len(ln)}, added "
                   f"{len(ln - lo)}, lost {len(lo - ln)} ({agree((len(ln - lo), len(lo - ln)) == (len(rn - ro), len(ro - rn)))}).")
        bo = jload(os.path.join(was, "out", "backlog.json"), {}) or {}
        bn = jload(os.path.join(now, "out", "backlog.json"), {}) or {}
        cls = lambda e: e.get("classification_override") or e["classification"]
        both = set(bo) & set(bn)
        moved = sorted(i for i in both if cls(bo[i]) != cls(bn[i]))
        status = sorted(i for i in both if bo[i].get("status") != bn[i].get("status"))
        added = sorted(set(bn) - set(bo))
        by_cls = {}
        for i in added:
            by_cls[cls(bn[i])] = by_cls.get(cls(bn[i]), 0) + 1
        mo, mn = backlog_rows(was), backlog_rows(now)
        both2 = set(mo) & set(mn)
        by_cls2 = {}
        for k in set(mn) - set(mo):
            by_cls2[mn[k][0]] = by_cls2.get(mn[k][0], 0) + 1
        second = (len(set(mn) - set(mo)), by_cls2, sum(mo[k][0] != mn[k][0] for k in both2),
                  sum(mo[k][1] != mn[k][1] for k in both2), len(set(mo) - set(mn)))
        totals = {}
        for e in bn.values():
            totals[cls(e)] = totals.get(cls(e), 0) + 1
        out.append(f"- Backlog: {len(bo)} -> {len(bn)}, added {len(added)} {dict(sorted(by_cls.items()))}, reclassified "
                   f"{len(moved)}, status changed {len(status)}, lost {len(set(bo) - set(bn))}; now "
                   f"{', '.join(f'{k} {v}' for k, v in sorted(totals.items()))}. Consistency check, same source (BACKLOG.md is "
                   f"rendered from backlog.json): "
                   f"{len(mo)} -> {len(mn)}, added {second[0]} {dict(sorted(by_cls2.items()))}, reclassified {second[2]}, "
                   f"status changed {second[3]}, lost {second[4]} ("
                   f"{agree(second == (len(added), by_cls, len(moved), len(status), len(set(bo) - set(bn))))}).")
        for i in moved:
            out.append(f"  - reclassified `{i}`: {cls(bo[i])} -> {cls(bn[i])} ({bn[i]['reason']})")
        briefs = lambda d: {f for f in os.listdir(os.path.join(d, "out", "candidates")) if f.endswith(".md")} - {"README.md"}
        fo, fn = briefs(was), briefs(now)
        named = lambda d: {r["file"] for r in jload(os.path.join(d, "out", "candidates", "candidates.json"), []) or []}
        jo, jn = named(was), named(now)
        out.append(f"- Candidate files: {len(fo)} -> {len(fn)}, added {len(fn - fo)}, removed {len(fo - fn)}. "
                   f"Consistency check, same source (candidates writes both): the files candidates.json names: "
                   f"{len(jo)} -> {len(jn)}, added {len(jn - jo)}, removed "
                   f"{len(jo - jn)} ({agree((len(jn - jo), len(jo - jn)) == (len(fn - fo), len(fo - fn)))}).")
        out += [f"  - added `{f}`" for f in sorted(fn - fo)] + [f"  - removed `{f}`" for f in sorted(fo - fn)]
    errs = fetch_errors(args)
    if errs is None:
        out.append("- Fetch errors: not counted (no `scan` marker in cache/collect-progress.log).")
    else:
        by, missing = errs
        out.append(f"- Collect fetch errors since the last `scan` marker: {sum(by.values())}"
                   + (f" ({', '.join(f'{k}: {v}' for k, v in sorted(by.items()))})" if by else "")
                   + f"; {missing} job{'' if missing == 1 else 's'} named there still ha{'s' if missing == 1 else 've'} "
                     "no cached log (no independent second count: the per-run `N errors` come from the same counter).")
    rerr = resolve_fetch_errors(args)
    if rerr is None:
        out.append("- Resolve fetch errors: not counted (no resolve.json).")
    else:
        out.append(f"- Resolve fetch errors (resolve.json): {rerr[0]}. " + (
            "Second method: not counted (no cache/ here; run it where `resolve` ran)." if rerr[1] is None else
            f"Second method, its jobs with no full log in cache/: {rerr[1]} ({agree(rerr[0] == rerr[1])})."))
    out.append("## Checks")
    if any(log_file(args, r["job_id"]) for r in load_failures(args)):
        ensure_out(args, keep_inputs=True)
        fc = rebuild_diff(src, from_cache=True)
        plain = rebuild_diff(src)
        out.append(f"- `rebuild-check --from-cache`: {'identical' if not fc else f'{len(fc)} differ'}; second method, "
                   f"`rebuild-check` (the inputs alone): {'identical' if not plain else f'{len(plain)} differ'}.")
        out += [f"  - {l}" for l in (fc or plain)[:20]]
    else:
        out.append("- `rebuild-check --from-cache`: not run (no cached log of failures.jsonl here; run it where `collect` ran).")
    out.append("## Outcome, by month of the run's creation (allruns.jsonl)")
    out.append("| month | completed runs | green after a re-run | failed | runs.jsonl: green after a re-run, failed |")
    out.append("|---|---|---|---|---|")
    ledger = {}
    for r in load_ledger(args).values():
        m = ledger.setdefault((r.get("date") or "")[:7], [0, 0])
        m[0] += r.get("conclusion") == "success"
        m[1] += r.get("conclusion") == "failure"
    rates = month_rates(load_allruns(args).values())
    for m in sorted(set(rates) | set(ledger)):
        (n, g, f), (lg, lf) = rates.get(m, (0, 0, 0)), ledger.get(m, [0, 0])
        gap = " (allruns.jsonl misses runs of this month)" if lg > g or lf > f else ""
        pct = lambda x: f"{x} ({100 * x / n:.1f} %)" if n else "-"
        out.append(f"| {m} | {n} | {pct(g)} | {pct(f)} | {lg}, {lf}{gap} |")
    out.append("Second method: the last column counts runs.jsonl rows (a green-after-re-run row needs a failed earlier "
               "attempt with a log; a failed row, a fetched log), so it is at most the allruns.jsonl figure; more means "
               "`collect --all-runs` did not cover that month.")
    since = args.since or scan.get("since") or scan.get("until")
    if scan.get("report_workflows"):
        if args.no_gh:
            out.append("- scan.json report_workflows: not counted (--no-gh).")
        else:
            for wf, months in extra_workflow_reruns(args, scan, since, scan["until"]).items():
                out.append(f"- `{wf}`, runs green after a re-run, {since}..{scan['until']}: "
                           + (", ".join(f"{m} {n}" for m, n in sorted(months.items())) or "none")
                           + " (weekly API listings, no second method).")
    out.append("## Failed runs by day: runs API against runs.jsonl")
    if args.no_gh:
        out.append("- not counted (--no-gh).")
    elif not (since and scan.get("until") and (scan.get("workflows") or on_gitlab())):
        out.append("- not counted: scan.json has no since/until or no workflows.")
    else:
        api, ledger, listed = api_failed_runs(scan, since, scan["until"]), load_ledger(args), load_allruns(args)
        api_bases(args, api, ledger, listed)
        out += failed_runs_by_day(api, ledger, listed, scan, since, scan["until"])
    print("\n".join(out))


# ---------------------------------------------------------------- selftest
def selftest_list_runs():
    """{case: passed} of list_runs, through the listings that use it: a week a query, a full window (the runs API stops
    at 1000 results) listed again in halves down to one day, only a full day reported, a run listed twice kept once."""
    import contextlib
    import datetime as dt
    import io
    zc, per_day, asked, real_gh = {}, {}, [], gh

    def fake_gh_runs(*argv, raw=False):
        """The runs API for `per_day` ({day: runs}): run ids day * 10000 + n, every 100th a green re-run; pages of 100,
        newest first, nothing past 1000."""
        opts = dict(x.split("=", 1) for x in argv if re.match(r"(created|status)=", x))
        asked.append(opts["created"])
        since, until = opts["created"].split("..")
        runs = [{"id": int(d[-2:]) * 10000 + n, "head_branch": "7.4", "event": "push", "created_at": f"{d}T00:00:00Z",
                 "run_attempt": 1 if n % 100 else 2}
                for d in sorted(per_day, reverse=True) if since <= d <= until for n in range(per_day[d])][:1000]
        jq, lines = argv[argv.index("--jq") + 1], []
        for i in range(0, max(1, len(runs)), 100):
            page = runs[i:i + 100]
            lines.append(f"# {len(page)}")
            for r in page:
                if "select(.run_attempt > 1)" in jq and r["run_attempt"] < 2:
                    continue
                lines.append(r["created_at"][:7] if jq.endswith(".created_at[0:7])") else
                             "\t".join([str(r["id"]), r["created_at"], "push", "7.4", ""]) if "@tsv" in jq else
                             json.dumps({"run_id": r["id"], "workflow": "u.yml", "event": "push", "branch": "7.4",
                                         "created_at": r["created_at"], "run_attempt": r["run_attempt"]}
                                        if "{run_id" in jq else r))
        return "\n".join(lines)

    def listed_by(days, call):
        """(what `call` returns, the windows asked, the warnings) with `days` as the API's runs."""
        per_day.clear()
        per_day.update(days)
        asked.clear()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            got = call()
        return got, list(asked), [x.strip() for x in err.getvalue().splitlines() if x.startswith("  ! ")]
    ids = lambda days: {int(d[-2:]) * 10000 + n for d, k in days.items() for n in range(k)}
    lr = argparse.Namespace(branches=[], skip_branches=[], jobs=1, workflows=["u.yml"], events=["push"], force=False,
                            since="2026-11-01", until="2026-11-10")
    window, real_fetch = "2026-11-01..2026-11-10", fetch_runs
    weeks = ["2026-11-01..2026-11-07", "2026-11-08..2026-11-10"]
    halves = [weeks[0], "2026-11-01..2026-11-04", "2026-11-05..2026-11-07", weeks[1]]
    # 7 days of 240 runs: the week is full, neither half is
    busy = {str(dt.date(2026, 11, d)): 240 for d in range(1, 8)}
    busy["2026-11-09"] = 5
    try:
        globals()["gh"] = fake_gh_runs
        got, q, warned = listed_by({"2026-11-01": 999, "2026-11-08": 3},
                                   lambda: failed_runs(lr, "u.yml", "push", window))
        zc["list_runs: a week under the limit is one query"] = (len(got), q, warned) == (1002, weeks, [])
        got, q, warned = listed_by(busy, lambda: failed_runs(lr, "u.yml", "push", window))
        zc["list_runs: failed_runs splits a full week"] = (sorted(r["id"] for r in got), q, warned) == (
            sorted(ids(busy)), halves, [])
        got, q, warned = listed_by(busy, lambda: api_failed_runs({"workflows": ["u.yml"]}, lr.since, lr.until))
        zc["list_runs: api_failed_runs splits a full week"] = (set(got), q, warned) == (ids(busy), halves, [])
        with tempfile.TemporaryDirectory() as fx:
            lr.dir = fx
            _, q, warned = listed_by(busy, lambda: collect_all_runs(lr))
            zc["list_runs: collect_all_runs splits a full week"] = (set(load_allruns(lr)), q, warned) == (
                ids(busy), halves, [])
            # the re-run listings keep 1 run in 100: the limit is counted before the filter
            globals()["fetch_runs"] = lambda args, runs, *a, **k: refetched.extend(r["id"] for r in runs)
            refetched = []
            _, q, warned = listed_by(busy, lambda: collect_reruns(lr, window, {}))
            zc["list_runs: collect --reruns splits a full week"] = (sorted(refetched), q, warned) == (
                sorted(i for i in ids(busy) if i % 10000 % 100 == 0), halves, [])
        got, q, warned = listed_by(busy, lambda: extra_workflow_reruns(None, {"report_workflows": ["u.yml"]},
                                                                       lr.since, lr.until))
        zc["list_runs: extra_workflow_reruns splits a full week"] = (got, q, warned) == (
            {"u.yml": {"2026-11": 22}}, halves, [])
        got, q, warned = listed_by({"2026-11-03": 1200, "2026-11-04": 2},
                                   lambda: failed_runs(lr, "u.yml", "push", weeks[0]))
        zc["list_runs: a full day is reported once, its neighbours complete"] = (len(got), q, warned) == (
            1002, [weeks[0], "2026-11-01..2026-11-04", "2026-11-01..2026-11-02", "2026-11-03..2026-11-04",
                   "2026-11-03..2026-11-03", "2026-11-04..2026-11-04", "2026-11-05..2026-11-07"],
            ["! u.yml push 2026-11-03: 1000 failure runs listed in one day, the runs API's limit: some may be missing"])
        # pages that shift while they are read list a run twice
        globals()["gh"] = lambda *a, **k: "# 3\n" + "\n".join(
            json.dumps({"id": i, "head_branch": b, "event": "push"}) for i, b in ((1, "7.4"), (1, "7.4"), (2, "8.1")))
        lr.skip_branches = ["8.1"]
        zc["failed runs: each kept once, skipped branches left out"] = [r["id"] for r in failed_runs(lr, "u.yml", "push", weeks[0])] == [1]
    finally:
        globals()["gh"], globals()["fetch_runs"] = real_gh, real_fetch
    return zc


def cmd_selftest(args):
    """Parse <case>.log with the "parser" block of the scan.json directory that cases.json names for it, and compare
    with <case>.expected.json (--update rewrites them). selftest/ holds the method's cases, which read only configs
    under selftest/; the optional selftest-analysis/, same layout, holds the cases an analysis builds from its own CI
    logs, read against its state directories."""
    here = os.path.dirname(os.path.abspath(__file__))
    cases, failed = {}, []
    st = RunStep("selftest: checks").__enter__()  # to the end of the process
    for sub_ in ("selftest", "selftest-analysis"):
        base = os.path.join(here, sub_)
        own = jload(os.path.join(base, "cases.json"), {}) or {}
        for case in sorted(own):
            name = case if sub_ == "selftest" else f"{sub_}/{case}"
            cases[name] = own[case]
            if sub_ == "selftest" and not own[case].startswith("selftest/"):
                failed.append(name)
                print(f"FAIL {name}: a method case reads {own[case]}/scan.json, which the method does not own: give it "
                      "a config under selftest/configs/ or move it to selftest-analysis/", file=sys.stderr)
                continue
            scan = jload(os.path.join(here, own[case], "scan.json"), {}) or {}
            apply_parser_config(scan.get("parser") or {})
            with open(os.path.join(base, f"{case}.log"), encoding="utf-8") as f:
                got = parse_log(f.read())[0]
            exp_path = os.path.join(base, f"{case}.expected.json")
            if args.update:
                jdump(exp_path, got)
            elif got != jload(exp_path):
                failed.append(name)
                print(f"FAIL {name}:\n  expected {json.dumps(jload(exp_path), ensure_ascii=False)}\n  got      "
                      f"{json.dumps(got, ensure_ascii=False)}", file=sys.stderr)
    apply_parser_config({})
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
        "re-run pass wins over a real pattern": (classify("A::t", "test", [
            dict(mo("s1", 1, (0, 0)), excerpt='Class "Vendor\\Missing" not found', _rerun=True),
            dict(mo("s2", 2, (0, 0)), excerpt='Class "Vendor\\Missing" not found')]), "flaky"),
        "real pattern without a re-run pass": (classify("A::t", "test", [
            dict(mo("s1", 1, (0, 0)), excerpt='Class "Vendor\\Missing" not found')]), "real"),
    }
    # recurrence_min_branches: a recurrence on feature/PR branches only needs that many branches, or a maintained one
    def ro(*branches):
        return [dict(mo(f"s{i}", i, (0, 0), i * 2 * 86400), branch=b) for i, b in enumerate(branches)]
    rec_cases = {
        "two PR branches, 2 days apart: unknown": (classify("A::t", "test", ro("a:fix", "b:feat")), "unknown"),
        "one occurrence on a maintained branch: flaky": (classify("A::t", "test", ro("a:fix", "7.4")), "flaky"),
        "4 feature branches: flaky": (classify("A::t", "test", ro("a:x", "b:x", "c:x", "d:x")), "flaky"),
        "recurrence_min_branches 0: flaky as before": (
            classify("A::t", "test", ro("a:fix", "b:feat"), rules={"recurrence_min_branches": 0}), "flaky"),
    }
    # fix_check date fallback: no fix commit, a merge date and scan.json base_branch
    def fo(rid, branch, date, base=None):
        return dict({"run_id": rid, "job_id": rid, "branch": branch, "sha": f"s{rid}", "date": date},
                    **({"base": base} if base else {}))
    fe = {"fixed_by": {"pr": 7, "merged_at": "2026-11-10T12:00:00Z"}, "occurrences": [
        fo(1, "develop", "2026-11-09"), fo(2, "develop", "2026-11-10"), fo(3, "develop", "2026-11-10"),
        fo(4, "develop", "2026-11-12"), fo(5, "feature/x", "2026-11-12", base="develop"), fo(6, "master", "2026-11-12")]}
    when = {2: "2026-11-10T11:00:00Z", 3: "2026-11-10T13:00:00Z"}
    fix_cases = {
        "after the merge on the base branch, PR and other branches apart": (
            fix_check(fe, None, {}, "develop", when), {"open_branches": [], "regressed_runs": [3, 4]}),
        "a bare merge date counts from the next day": (
            fix_check(dict(fe, fixed_by={"merged_at": "2026-11-10"}), None, {}, "develop", when),
            {"open_branches": [], "regressed_runs": [4]}),
        "no base_branch: nothing to check": (fix_check(fe, None, {}, "", when), {}),
        "no merge date: nothing to check": (fix_check(dict(fe, fixed_by={"pr": 7}), None, {}, "develop", when), {}),
        "a fix commit: the commit check, unchanged": (
            fix_check(dict(fe, fixed_by={"merged_at": "2026-11-10", "commits": {"develop": "abc"}}), None,
                      {"regressed_runs": [9]}, "develop", when), {"open_branches": [], "regressed_runs": [9]}),
    }
    # end to end: a push on the base branch at 13:00 on the merge day (12:00), its run in runs.jsonl only
    import tempfile
    with tempfile.TemporaryDirectory() as fx:
        ns = argparse.Namespace(dir=fx, repo=None)
        jdump(os.path.join(fx, "scan.json"), {"base_branch": "develop"})
        run = {"date": "2026-11-10", "conclusion": "failure", "branch": "develop", "workflow": "u.yml", "event": "push"}
        with open(os.path.join(fx, "runs.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps(dict(run, run_id=3, failed_job_ids=[31], parsed_job_ids=[31])) + "\n")
        with open(os.path.join(fx, "failures.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps(dict(run, run_id=3, job_id=31, job="Unit", sha="s3", key="A::t", kind="test",
                                    section="failure", excerpt="boom", component="src/X")) + "\n")
        jdump(os.path.join(fx, "cache", "runs", "3.json"), {"id": 3, "created_at": "2026-11-10T13:00:00Z"})
        cmd_classify(ns)
        eid = next(iter(jload(os.path.join(fx, "out", "backlog.json"))))
        jdump(os.path.join(fx, "manual.json"), {eid: {"fixed_by": {"pr": 7, "merged_at": "2026-11-10T12:00:00Z"}}})
        cmd_classify(ns)
        fix_cases["the git-ignored cache/runs/ does not feed the date check"] = (
            jload(os.path.join(fx, "out", "backlog.json"))[eid]["fix_check"], {})
        # a later push run: regressed by date; a fix commit recorded afterwards must not inherit it, unchecked
        with open(os.path.join(fx, "runs.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(dict(run, run_id=4, date="2026-11-12", failed_job_ids=[41], parsed_job_ids=[41])) + "\n")
        with open(os.path.join(fx, "failures.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(dict(run, run_id=4, job_id=41, date="2026-11-12", job="Unit", sha="s4", key="A::t",
                                    kind="test", section="failure", excerpt="boom", component="src/X")) + "\n")
        cmd_classify(ns)
        by_date = jload(os.path.join(fx, "out", "backlog.json"))[eid]["fix_check"]
        man = jload(os.path.join(fx, "manual.json"))
        man[eid]["fixed_by"] = dict(man[eid]["fixed_by"], commits={"develop": "abc"})
        jdump(os.path.join(fx, "manual.json"), man)
        cmd_classify(ns)
        fix_cases["date runs never pass for a commit check (no --repo)"] = (
            (by_date, jload(os.path.join(fx, "out", "backlog.json"))[eid]["fix_check"]),
            ({"open_branches": [], "regressed_runs": [4]}, {"open_branches": [], "regressed_runs": []}))
    # time rules in UTC days, from committed dates only: upmerge = a series the same day, the day before or after;
    # recurrence = >= recurrence_min_hours / 24 days between the first and the last free failure
    def day_class(runs, cache=None):
        """runs: (run id, branch, created_at or None for a run in runs.jsonl only, date) -> class of A::t"""
        with tempfile.TemporaryDirectory() as fx:
            jdump(os.path.join(fx, "scan.json"), {})
            with open(os.path.join(fx, "runs.jsonl"), "w", encoding="utf-8") as f, \
                    open(os.path.join(fx, "allruns.jsonl"), "w", encoding="utf-8") as fa, \
                    open(os.path.join(fx, "failures.jsonl"), "w", encoding="utf-8") as ff:
                for rid, branch, created, date in runs:
                    row = {"run_id": rid, "branch": branch, "workflow": "u.yml", "event": "push", "sha": f"s{rid}",
                           "date": date, "conclusion": "failure"}
                    f.write(json.dumps(dict(row, failed_job_ids=[rid * 10], parsed_job_ids=[rid * 10])) + "\n")
                    if created:
                        fa.write(json.dumps(dict(row, created_at=created, run_attempt=1)) + "\n")
                    ff.write(json.dumps(dict(row, job_id=rid * 10, job="Unit", key="A::t", kind="test", section="failure",
                                             excerpt="boom", component="src/X")) + "\n")
            for rid, created in (cache or {}).items():
                jdump(os.path.join(fx, "cache", "runs", f"{rid}.json"), {"id": rid, "created_at": created})
            ns = argparse.Namespace(dir=fx, repo=None)
            cmd_classify(ns)
            return next(iter(jload(os.path.join(fx, "out", "backlog.json")).values()))["classification"]
    series = [(11, "7.4", "2026-11-10T21:00:00Z", "2026-11-10"), (12, "7.4", "2026-11-10T22:00:00Z", "2026-11-10"),
              (13, "7.4", "2026-11-10T23:00:00Z", "2026-11-10")]
    fix_cases["upmerge: a failure the next day within 24 h of a series belongs to it"] = (
        day_class(series + [(20, "7.3", "2026-11-11T22:00:00Z", "2026-11-11")]), "real")
    fix_cases["upmerge: a failure the next day beyond 24 h of a series belongs to it too"] = (
        day_class(series + [(20, "7.3", "2026-11-11T23:30:00Z", "2026-11-11")]), "real")
    rec_runs = [(1, "7.4", "2026-11-10T23:00:00Z", "2026-11-10"), (3, "7.4", None, "2026-11-12")]
    fix_cases["recurrence: 2 days apart, a run known by its date only, with or without cache/runs"] = (
        (day_class(rec_runs), day_class(rec_runs, {3: "2026-11-12T00:30:00Z"}),
         day_class(rec_runs, {3: "2026-11-12T23:30:00Z"})), ("flaky", "flaky", "flaky"))
    fix_cases["recurrence: the next day is not 2 days"] = (
        day_class([(1, "7.4", "2026-11-10T00:30:00Z", "2026-11-10"), (3, "7.4", "2026-11-11T23:30:00Z", "2026-11-11")]),
        "unknown")
    cases = dict(cases, fix_check_date=None)
    st.done = len(cases)
    bad = {k: got for k, (got, exp) in fix_cases.items() if got != exp}
    if bad:
        failed.append("fix_check_date")
        print(f"FAIL fix_check_date: {bad}", file=sys.stderr)
    cases = dict(cases, mass_failure=None)
    st.done = len(cases)
    bad = {k: got[0] for k, (got, exp) in mass_cases.items() if got[0] != exp}
    if bad:
        failed.append("mass_failure")
        print(f"FAIL mass_failure: {bad}", file=sys.stderr)
    cases = dict(cases, recurrence_branches=None)
    st.done = len(cases)
    bad = {k: got[0] for k, (got, exp) in rec_cases.items() if got[0] != exp}
    if bad:
        failed.append("recurrence_branches")
        print(f"FAIL recurrence_branches: {bad}", file=sys.stderr)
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
        carried = sorted((r["job_id"], r["key"]) for r in load_failures(ns))
    # rebuild-check --from-cache: a rule that stops matching leaves failures.jsonl as it is (parse keeps the old
    # records), so only the strict parse shows it. Job 11 is not cached and job 91 is a truncated log: both keep
    # their record. Run 999 and job 82 of run 8 are in runs.jsonl with no record and no log.
    with tempfile.TemporaryDirectory() as fx:
        apply_parser_config({"parsers": ["phpunit", "failed_step", "infra"],
                             "failed_step": {"rules": [["npm install -g some-cli", "", "infra", ""]]}})
        ns = argparse.Namespace(dir=fx, repo=None)
        jdump(os.path.join(fx, "scan.json"), {})
        with open(os.path.join(here, "selftest", "failed-step-infra.log"), encoding="utf-8") as f:
            save_job(ns, 8, 81, "Unit (8.4)", f.read())
        save_job(ns, 9, 91, "Unit (8.4)", "tail only\n", original_lines=500)
        for rid in (8, 9):
            jdump(os.path.join(fx, "cache", "runs", f"{rid}.json"),
                  {"id": rid, "workflow": "unit-tests.yml", "branch": "7.4", "event": "push", "sha": f"sha{rid}",
                   "created_at": "2026-11-02T00:00:00Z", "conclusion": "failure"})
        with open(os.path.join(fx, "failures.jsonl"), "w", encoding="utf-8") as f:
            for r in (rec(11, "A::t", "boom"), rec(91, "D::t", "boom")):
                f.write(json.dumps(r) + "\n")
        cmd_parse(ns)
        cmd_classify(ns)
        fc_same = rebuild_diff(fx, from_cache=True)
        rows = [dict(r, failed_job_ids=r["failed_job_ids"] + [82] * (r["run_id"] == 8)) for r in load_ledger(ns).values()]
        with open(os.path.join(fx, "runs.jsonl"), "w", encoding="utf-8") as f:
            for r in rows + [{"run_id": 999, "failed_job_ids": [9990], "parsed_job_ids": [9990]}]:
                f.write(json.dumps(r) + "\n")
        cmd_parse(ns)
        cmd_classify(ns)
        fc_row = rebuild_diff(fx, from_cache=True)
        apply_parser_config({})  # the rule is gone
        fc_plain = rebuild_diff(fx)
        fc_lost = rebuild_diff(fx, from_cache=True)
        # parse --strict applies the retraction to both files, and still keeps jobs 11 and 91
        cmd_parse(argparse.Namespace(dir=fx, repo=None, strict=True))
        cmd_classify(ns)
        strict_recs = sorted((r["job_id"], r["key"]) for r in load_failures(ns))
        strict_left = rebuild_diff(fx, from_cache=True)
    strict_want = [(11, "A::t"), (81, "UNATTRIBUTED Unit (8.4)"), (91, "D::t")]
    cases = dict(cases, parse_strict=None)
    st.done = len(cases)
    if strict_recs != strict_want or strict_left:
        failed.append("parse_strict")
        print(f"FAIL parse_strict: expected {strict_want} and nothing left, got {strict_recs} and {strict_left}",
              file=sys.stderr)
    fc_want = ["failures.jsonl committed only: job 81 INFRA npm install -g some-cli#",
               "failures.jsonl rebuilt only: job 81 UNATTRIBUTED Unit (8.4)#"]
    cases = dict(cases, rebuild_check_from_cache=None)
    st.done = len(cases)
    fc_rows = ["runs.jsonl committed only: run 8", "runs.jsonl committed only: run 999", "runs.jsonl rebuilt only: run 8"]
    if (fc_same or fc_row != fc_rows or fc_plain
            or [w for w in fc_want if not any(l.startswith(w) for l in fc_lost)]
            or [l for l in fc_lost if l.startswith("failures.jsonl") and " job 81 " not in l]):
        failed.append("rebuild_check_from_cache")
        print(f"FAIL rebuild_check_from_cache: identical {fc_same}, stale row {fc_row}, rule gone without the cache "
              f"{fc_plain}, rule gone from the cache {fc_lost}", file=sys.stderr)
    # failures.jsonl: a line per distinct failure and a line per job give back the records parse was given
    lay = {}
    with tempfile.TemporaryDirectory() as fx:
        ns = argparse.Namespace(dir=fx, repo=None)
        path = os.path.join(fx, "failures.jsonl")
        jdump(os.path.join(fx, "scan.json"), {})

        def put(lines, mode="w"):
            with open(path, mode, encoding="utf-8") as f:
                f.writelines(json.dumps(o) + "\n" for o in lines)

        def stops(fn):
            try:
                fn(ns)
            except SystemExit:
                return True
            return False

        def dumped(recs):
            return sorted(json.dumps(r, sort_keys=True) for r in recs)
        given = [rec(11, "A::t", "boom"), rec(21, "A::t", "boom"), dict(rec(31, "A::t", "boom"), component="src/Y"),
                 rec(11, "B::t", "bang")]
        put(given)
        cmd_parse(ns)
        with open(path, encoding="utf-8") as f:
            written = [json.loads(l) for l in f]
        lay["the records come back, run fields included"] = dumped(load_failures(ns)) == dumped(
            dict(r, sig=sig_of("test", r["excerpt"])) for r in given)
        lay["a line per distinct failure, then a line per job, no run field"] = (
            [o.get("jobs") for o in written] == [[11, 21], [31], [11], None, None, None]
            and [o["job_id"] for o in written[3:]] == [11, 21, 31] and not any(k in o for o in written for k in RUN_FIELDS))
        import contextlib
        import io
        shown = io.StringIO()
        with contextlib.redirect_stdout(shown):
            cmd_seen(argparse.Namespace(dir=fx, run=None, job=None, excerpt=None, key="^A::t$", occurrences=2))
        lay["seen --occurrences lists the latest ones"] = [l for l in shown.getvalue().splitlines() if l[:2] == "  "] == [
            "  2026-11-04 7.4 sha2 run 2 job 21 Unit (8.4)", "  2026-11-05 7.4 sha3 run 3 job 31 Unit (8.4)"]
        put([dict(written[0], jobs=[11, 31])], "a")  # the other side of a merge: same failure, another job
        cmd_parse(ns)
        with open(path, encoding="utf-8") as f:
            lay["the lines of both sides of a merge are joined"] = json.loads(f.readline())["jobs"] == [11, 21, 31]
        put([dict(rec(11, "A::t", "boom"), branch="?", date="")])
        cmd_parse(ns)
        lay["a record with unknown run fields takes those of runs.jsonl"] = [
            (r["branch"], r["date"]) for r in load_failures(ns)] == [("7.4", "2026-11-03")]
        put([dict(rec(11, "A::t", "boom"), branch="8.0")])
        with open(path, encoding="utf-8") as f:
            text = f.read()
        with open(path, encoding="utf-8") as f:
            lay["a record that contradicts runs.jsonl stops the write"] = stops(cmd_parse) and f.read() == text
        put([dict(written[0], jobs=[11, 51])])
        lay["a job with no job line stops the load"] = stops(load_failures)
        put([written[0], written[3], {"job_id": 21, "run_id": 9, "job": "Unit (8.4)"}])
        lay["a job of a run that runs.jsonl lacks stops the load"] = stops(load_failures)
    cases = dict(cases, failures_layout=None)
    st.done = len(cases)
    if not all(lay.values()):
        failed.append("failures_layout")
        print(f"FAIL failures_layout: {[k for k, v in lay.items() if not v]}", file=sys.stderr)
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
    # rebuild-check leaves the inputs as they are: a stale out/ is classified without saving manual.json or the STAMP
    with tempfile.TemporaryDirectory() as fx:
        with open(os.path.join(fx, "failures.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps(rec(11, "A::t", "boom")) + "\n")
        jdump(os.path.join(fx, "scan.json"), {})
        ns = argparse.Namespace(dir=fx, repo=None, from_cache=False)
        cmd_parse(ns)
        cmd_classify(ns)
        aid = next(iter(jload(os.path.join(fx, "out", "backlog.json"))))
        raw = json.dumps({aid: {"status": "triaged"}}, indent=1)  # no final newline: save_manual would add one
        with open(os.path.join(fx, "manual.json"), "w", encoding="utf-8") as f:
            f.write(raw)
        cmd_rebuild_check(ns)
        with open(os.path.join(fx, "manual.json"), encoding="utf-8") as f:
            rc_kept = f.read() == raw
        with open(os.path.join(fx, "out", "STAMP"), encoding="utf-8") as f:
            rc_stale = f.read().strip() != inputs_hash(ns)
        rc_used = jload(os.path.join(fx, "out", "backlog.json"))[aid]["status"] == "triaged"
        ensure_out(ns)
        with open(os.path.join(fx, "manual.json"), encoding="utf-8") as f:
            rc_saved = f.read().endswith("\n")
    if not (rc_kept and rc_stale and rc_used and rc_saved):
        failed.append("rebuild_check_read_only")
        print(f"FAIL rebuild_check_read_only: manual.json kept {rc_kept}, STAMP left stale {rc_stale}, "
              f"manual.json read {rc_used}, next reader saves {rc_saved}", file=sys.stderr)
    cases = dict(cases, rebuild_check_read_only=None)
    st.done = len(cases)
    # candidates: candidates.json and others.json split the backlog (the board concatenates them). One fixer target
    # (A, flaky on a maintained branch); every other entry leaves by a different filter of the candidate list.
    with tempfile.TemporaryDirectory() as fx:
        with open(os.path.join(fx, "failures.jsonl"), "w", encoding="utf-8") as f:
            for r in (rec(11, "A::t", "Idle timeout reached"), rec(21, "A::t", "Idle timeout reached"),
                      rec(31, "B::t", 'Class "X" not found'),  # class real
                      dict(rec(41, "INFRA x", "boom"), kind="infra"),
                      dict(rec(51, "UNATTRIBUTED Unit (8.4)", "x"), kind="unattributed"),
                      rec(61, "C::t", "Idle timeout reached"), rec(71, "C::t", "Idle timeout reached"),  # status fixed below
                      dict(rec(81, "D::t", "boom"), branch="chore/skip"),  # out_of_scope_branches
                      dict(rec(91, "E::t", "boom"), branch="feat/x")):  # candidate_min_branches
                f.write(json.dumps(r) + "\n")
        jdump(os.path.join(fx, "scan.json"), {"out_of_scope_branches": ["chore/skip"], "candidate_min_branches": 2})
        ns = argparse.Namespace(dir=fx, repo=None, kb=os.path.join(fx, "KB.md"))
        cmd_parse(ns)
        cmd_classify(ns)
        ids_ = {i.split("#")[0]: i for i in jload(os.path.join(fx, "out", "backlog.json"))}
        jdump(os.path.join(fx, "manual.json"), {ids_["C::t"]: {"status": "fixed"}, ids_["A::t"]: {"status": "triaged", "cause": "dst"}})
        jdump(os.path.join(fx, "causes.json"), {"dst": {"title": "T", "mechanism": "M", "evidence": ["e1"], "fix_idea": "F",
                                                        "board": ""}})
        cmd_candidates(ns)
        split_groups = jload(os.path.join(fx, "out", "candidates", "groups.json"))
        split_cause = {r["test"]: r["cause"] for n in ("candidates.json", "others.json")
                       for r in jload(os.path.join(fx, "out", "candidates", n))}
        split_bl = set(jload(os.path.join(fx, "out", "backlog.json")))
        split_c, split_o = ([f"{r['test']}#{r['sig']}" for r in jload(os.path.join(fx, "out", "candidates", n))]
                            for n in ("candidates.json", "others.json"))
        split_g = {n: {r["test"]: "/".join(r.get("group") or ["missing"]) for r in jload(os.path.join(fx, "out", "candidates", n))}
                   for n in ("candidates.json", "others.json")}
    # candidates: every record of both files carries its board group
    want_g = {"candidates.json": {"A::t": "analyzed/"},
              "others.json": {"B::t": "others/realsig", "C::t": "others/fixed", "D::t": "todo/unknown", "E::t": "todo/unknown",
                              "INFRA x": "todo/ci", "UNATTRIBUTED Unit (8.4)": "others/unattributed"}}
    cases = dict(cases, candidates_group=None)
    st.done = len(cases)
    if split_g != want_g:
        failed.append("candidates_group")
        print(f"FAIL candidates_group: expected {want_g}, got {split_g}", file=sys.stderr)
    # groups.json beside both files: A's cause card, its prompt from fixer-prompt.md; each record carries its cause
    sg = split_groups[0] if len(split_groups) == 1 else {}
    groups_file = {
        "one card": len(split_groups) == 1 and sg.get("id") == "dst",
        "card fields": {k: sg.get(k) for k in ("board", "group", "title", "mechanism", "evidence", "fix_idea", "members",
                                                 "entries", "failures")}
                       == {"board": "", "group": ["analyzed", ""], "title": "T", "mechanism": "M", "evidence": ["e1"],
                           "fix_idea": "F", "members": [ids_["A::t"]], "entries": 1, "failures": 2},
        "prompt names the slug, a member and the Pick command": all(x in sg.get("prompt", "") for x in (
            "`dst`", ids_["A::t"], f"--dir {os.path.relpath(fx, os.path.dirname(here))} claim dst --board <id>")),
        "prompt placeholders filled": "{" not in sg.get("prompt", "{"),
        "cause field": split_cause == {"A::t": "dst", "B::t": "", "C::t": "", "D::t": "", "E::t": "", "INFRA x": "",
                                       "UNATTRIBUTED Unit (8.4)": ""},
    }
    cases = dict(cases, groups_file=None)
    st.done = len(cases)
    if not all(groups_file.values()):
        failed.append("groups_file")
        print(f"FAIL groups_file: {[k for k, v in groups_file.items() if not v]}; got {split_groups}", file=sys.stderr)
    # board_group: one entry per group and subgroup of the Candidates site, the first-match order, the field
    # defaults (case list approved by the user, 2026-12-08; next-action groups, 2026-12-10)
    def oc(date="2026-11-01", branch="main"):
        return {"run_id": 1, "job_id": 1, "branch": branch, "date": date}
    def be(status="new", board="", kind="test", cls="unknown", **kw):
        return {"key": "A::t", "status": status, "board": board, "kind": kind, "classification": cls,
                "occurrences": [oc()], **kw}
    old = [oc("2026-08-31")]
    group_cases = {
        "board": (be("triaged", "fix-1", cls="flaky"), "board/"),
        "triaged flaky with no cause": (be("triaged", cls="flaky"), "todo/nocause"),
        "not flaky by status": (be("not-flaky"), "others/ruled"),
        "not flaky by class": (be("triaged", cls="real"), "others/ruled"),
        "wontfix is ruled": (be("wontfix", cls="flaky"), "others/ruled"),
        "triaged ci entry with no card": (be("triaged", kind="infra", cls="infra"), "todo/ci"),
        "infra override on a test entry": (be(classification_override="infra"), "todo/ci"),
        "closed ci entry: not-flaky": (be("not-flaky", kind="infra", cls="infra"), "others/ruled"),
        "closed crash: wontfix": (be("wontfix", kind="fatal", cls="real"), "others/ruled"),
        "ci entry with a cause: ci card": (be("triaged", kind="infra", cls="infra", cause="dst"), "ci/"),
        "a ci card stays in ci when its cause holds a board": (be("triaged", kind="fatal", cause="pinned"), "ci/"),
        "fixed ci entry": (be("fixed", kind="infra", cls="infra", cause="dst"), "others/fixed"),
        "state leak, new": (be(classification_override="state-leak"), "todo/flakysig"),
        "state leak with a cause": (be("triaged", classification_override="state-leak", cause="dst"), "analyzed/"),
        "state leak with no cause": (be("triaged", classification_override="state-leak"), "todo/nocause"),
        "inconclusive": (be("triaged"), "triaged/inconclusive"),
        "watch failing on the cutoff day": (be("triaged", occurrences=[oc("2026-09-01")]), "triaged/inconclusive"),
        "watch expired": (be("triaged", occurrences=old), "others/expired"),
        "expiry counts in-scope failures only": (be("triaged", occurrences=old + [oc(branch="chore/skip")]), "others/expired"),
        "a watch on a board record does not expire": (be("triaged", "fix-1", occurrences=old), "board/"),
        "a reported entry does not expire": (be("reported", occurrences=old), "triaged/inconclusive"),
        "a flaky verdict does not expire": (be("triaged", cls="flaky", occurrences=old), "todo/nocause"),
        "status new does not expire": (be(occurrences=old), "todo/unknown"),
        "flaky signature": (be(cls="flaky"), "todo/flakysig"),
        "unknown": (be(), "todo/unknown"),
        "real signature": (be(cls="real"), "others/realsig"),
        "new ci entry": (be(kind="infra", cls="infra"), "todo/ci"),
        "fixed": (be("fixed", cls="flaky"), "others/fixed"),
        "regressed": (be("regressed", cls="flaky"), "regressed/again"),
        "regressed before board": (be("regressed", "fix-1", cls="flaky"), "regressed/again"),
        "regressed before cause": (be("regressed", cls="flaky", cause="dst"), "regressed/again"),
        "fixed, a branch the fix does not reach": (be("fixed", cls="flaky", fix_check={"open_branches": ["main"]}),
                                                   "regressed/open"),
        "fixed, that branch out of scope": (be("fixed", cls="flaky", fix_check={"open_branches": ["chore/skip"]}),
                                            "others/fixed"),
        "fixed real, a branch the fix does not reach": (be("fixed", cls="real", fix_check={"open_branches": ["main"]}),
                                                        "others/fixed"),
        "crash": (be(kind="fatal", key="FATAL boom"), "todo/ci"),
        "crash of class flaky": (be(kind="fatal", cls="flaky", key="FATAL boom"), "todo/ci"),
        "crash of class real": (be(kind="fatal", cls="real", key="FATAL boom"), "todo/ci"),
        "unattributed": (be(kind="unattributed"), "others/unattributed"),
        "wontfix leaves its board card": (be("wontfix", "fix-1", cls="flaky"), "others/ruled"),
        "not flaky leaves its board card": (be("not-flaky", "fix-1", cls="flaky"), "others/ruled"),
        "wontfix leaves its cause card": (be("wontfix", cls="flaky", cause="dst"), "others/ruled"),
        "a ci card keeps its wontfix entry": (be("wontfix", kind="fatal", cause="pinned"), "ci/"),
        "fixed before board": (be("fixed", "fix-1"), "others/fixed"),
        "own board before ci with no card": (be(board="fix-1", kind="fatal"), "board/"),
        "board before unattributed": (be(board="fix-1", kind="unattributed"), "board/"),
        "crash before triaged": (be("triaged", kind="fatal"), "todo/ci"),
        "unattributed before triaged": (be("triaged", kind="unattributed"), "others/unattributed"),
        "no status": ({k: v for k, v in be().items() if k != "status"}, "todo/unknown"),
        "class override": (be(classification_override="real"), "others/realsig"),
        "cause card": (be("triaged", cls="flaky", cause="dst"), "analyzed/"),
        "cause on the board": (be("triaged", cls="flaky", cause="pinned"), "board/"),
        "unknown cause slug": (be("triaged", cls="flaky", cause="gone"), "todo/nocause"),
        "fixed before cause": (be("fixed", cls="flaky", cause="dst"), "others/fixed"),
        "crash with a cause: ci card": (be("triaged", kind="fatal", cls="flaky", cause="dst"), "ci/"),
    }
    cases = dict(cases, board_group=None)
    st.done = len(cases)
    cs, gskip, gcut = {"dst": {"board": ""}, "pinned": {"board": "fix-9"}}, ("chore/skip",), "2026-09-01"
    got_g = {k: "/".join(board_group(e, cs, gskip, gcut)) for k, (e, exp) in group_cases.items()}
    bad = {k: got_g[k] for k, (e, exp) in group_cases.items() if got_g[k] != exp}
    for k, got, exp in (("a state leak is a candidate", bool(candidate_scopes(be(classification_override="state-leak"))), True),
                        ("a ci entry is no candidate", bool(candidate_scopes(be(classification_override="infra"))), False),
                        ("cause board wins", effective_board(be(board="fix-1", cause="pinned"), cs), "fix-9"),
                        ("own board when the cause has none", effective_board(be(board="fix-1", cause="dst"), cs), "fix-1"),
                        ("cutoff 90 days before until", watch_cutoff({"until": "2026-12-10"}), "2026-09-11"),
                        ("no until, no expiry", watch_cutoff({}), "")):
        if got != exp:
            bad[k] = got
    # One rule: Others holds no fixer target (candidate_scopes), the open groups hold the fixed ones a fix misses.
    bad.update({f"candidate in {got_g[k]}: {k}": "candidate" for k, (e, exp) in group_cases.items()
                if got_g[k].startswith("others/") and candidate_scopes(e, gskip, gcut)})
    bad.update({f"no candidate in {got_g[k]}: {k}": "none" for k, (e, exp) in group_cases.items()
                if got_g[k] == "regressed/open" and not candidate_scopes(e, gskip, gcut)})
    if bad:
        failed.append("board_group")
        print(f"FAIL board_group: {bad}", file=sys.stderr)
    cases = dict(cases, candidates_split=None)
    st.done = len(cases)
    if (len(split_bl) != 7 or [i.split("#")[0] for i in split_c] != ["A::t"] or len(split_o) != len(set(split_o))
            or set(split_c) & set(split_o) or set(split_c) | set(split_o) != split_bl):
        failed.append("candidates_split")
        print(f"FAIL candidates_split: backlog {sorted(split_bl)}, candidates.json {split_c}, others.json {sorted(split_o)}",
              file=sys.stderr)
    # annotate --cause and the cause command (refusals leave manual.json and causes.json as they were)
    def refused(fn, ns_):
        try:
            fn(ns_)
        except SystemExit:
            return True
        return False
    with tempfile.TemporaryDirectory() as fx:
        with open(os.path.join(fx, "failures.jsonl"), "w", encoding="utf-8") as f:
            for r in (rec(11, "A::t", "boom"), rec(21, "B::t", "boom"), rec(31, "C::t", "boom"), rec(41, "D::t", "boom"),
                      dict(rec(51, "FATAL x", "boom"), kind="fatal")):
                f.write(json.dumps(r) + "\n")
        jdump(os.path.join(fx, "scan.json"), {})
        jdump(os.path.join(fx, "causes.json"), {"dst": {"board": ""}, "pinned": {"board": "fix-9"}})
        cmd_parse(argparse.Namespace(dir=fx, repo=None))

        def an(match, **kw):
            return argparse.Namespace(**{**dict(dir=fx, match=match, status=None, owner=None, override=None, notes=None,
                                                append_notes=None, board=None, fixed_by=None, merged_at=None,
                                                fix_commit=None, all_sigs=False, cause=None), **kw})
        def man(key):
            return next((v for k, v in (jload(os.path.join(fx, "manual.json"), {}) or {}).items() if k.startswith(key)), {})
        cmd_annotate(an("^A::t#", status="triaged", override="flaky", cause="dst"))
        annotate_cause = {"sets the cause with the verdict": man("A::t#").get("cause") == "dst"}
        for k, ns_ in (("refuses status new", an("^B::t#", override="flaky", cause="dst")),
                       ("refuses a class other than flaky", an("^B::t#", status="triaged", cause="dst")),
                       ("refuses status not-flaky", an("^B::t#", status="not-flaky", override="flaky", cause="dst")),
                       ("refuses an unknown slug", an("^A::t#", cause="gone")),
                       ("refuses a board other than the cause's", an("^C::t#", status="triaged", override="flaky",
                                                                       board="fix-1", cause="pinned"))):
            annotate_cause[k] = refused(cmd_annotate, ns_) and man(k == "refuses an unknown slug" and "A::t#" or "B::t#"
                                                                   if "board" not in k else "C::t#").get("cause", "") == (
                "dst" if k == "refuses an unknown slug" else "")
        annotate_cause["'' refused on a flaky verdict with no board"] = (refused(cmd_annotate, an("^A::t#", cause=""))
                                                                          and man("A::t#").get("cause") == "dst")
        cmd_annotate(an("^A::t#", cause="", board="fix-3"))
        annotate_cause["'' removes it, a board record kept"] = "cause" not in man("A::t#") and man("A::t#").get("board") == "fix-3"
        # a verdict leaves a next action (flaky: a card; not-flaky: class real); a notes edit is no verdict
        verdict = {
            "refuses a flaky verdict with no cause": refused(cmd_annotate, an("^B::t#", status="triaged", override="flaky"))
                                                     and man("B::t#").get("status", "new") == "new",
            "refuses triaged with class real": refused(cmd_annotate, an("^B::t#", status="triaged", override="real"))
                                               and man("B::t#").get("status", "new") == "new"}
        cmd_annotate(an("^C::t#", status="triaged", override="flaky", board="fix-4"))
        verdict["a flaky verdict on a board record needs no cause"] = man("C::t#").get("status") == "triaged"
        bl_ = jload(os.path.join(fx, "out", "backlog.json"))
        bid = next(k for k in bl_ if k.startswith("B::t#"))
        bl_[bid].update(status="triaged", classification_override="flaky")  # a verdict older than the rule
        jdump(os.path.join(fx, "out", "backlog.json"), bl_)
        cmd_annotate(an("^B::t#", append_notes="seen again"))
        verdict["a notes edit on an older flaky verdict with no cause passes"] = "seen again" in man("B::t#").get("notes", "")
        cmd_annotate(an("^B::t#", status="not-flaky"))
        verdict["not-flaky sets class real"] = (man("B::t#").get("status"), man("B::t#").get("classification_override")) \
                                               == ("not-flaky", "real")
        cmd_annotate(an("^C::t#", status="not-flaky", override="infra"))
        verdict["--override wins over not-flaky's class real"] = man("C::t#").get("classification_override") == "infra"

        def cz(slug, **kw):
            return argparse.Namespace(**{**dict(dir=fx, slug=slug, title=None, mechanism=None, evidence=None,
                                                fix_idea=None, board=None, ticket=None, actionable=None, by=None,
                                                why=None), **kw})
        def cause_of(slug):
            return (jload(os.path.join(fx, "causes.json"), {}) or {}).get(slug)
        cause_cmd = {k: refused(cmd_cause, ns_) and cause_of(ns_.slug) is None for k, ns_ in (
            ("refuses an uppercase slug", cz("Dst-x", title="T", mechanism="M")),
            ("refuses a slug over 40 characters", cz("a" * 41, title="T", mechanism="M")),
            ("refuses a slug shaped like a board id", cz("fix-12", title="T", mechanism="M")),
            ("refuses a slug shaped like a suffixed board id", cz("fix-02-sqlcommon", title="T", mechanism="M")),
            ("a new slug needs a title and a mechanism", cz("new-one", title="T")))}
        cmd_cause(cz("new-one", title=" T ", mechanism="M", evidence=["e1", " ", "e2"], fix_idea="F"))
        no_verdict = {f: "" for f in ACTIONABLE_FIELDS}
        cause_cmd["creates every field"] = cause_of("new-one") == {"title": "T", "mechanism": "M", "evidence": ["e1", "e2"],
                                                                   "fix_idea": "F", "board": "", "ticket": "", **no_verdict}
        cmd_cause(cz("new-one", fix_idea="G", board="ux-03"))
        cause_cmd["an edit keeps the other fields"] = cause_of("new-one") == {
            "title": "T", "mechanism": "M", "evidence": ["e1", "e2"], "fix_idea": "G", "board": "ux-03", "ticket": "",
            **no_verdict}
        cmd_cause(cz("new-one", ticket=" T-7 "))
        cause_cmd["sets the ticket"] = cause_of("new-one")["ticket"] == "T-7" and cause_of("new-one")["board"] == "ux-03"
        cmd_cause(cz("new-one", ticket=""))
        cause_cmd["ticket '' removes it"] = cause_of("new-one")["ticket"] == ""
        cause_cmd["refuses a board another cause holds"] = (refused(cmd_cause, cz("new-one", board="fix-9"))
                                                            and cause_of("new-one")["board"] == "ux-03")
        cause_cmd["refuses a malformed board id"] = (refused(cmd_cause, cz("new-one", board="12"))
                                                     and cause_of("new-one")["board"] == "ux-03")
        cmd_cause(cz("new-one", board="fix-02-sqlcommon"))
        cause_cmd["accepts a suffixed board id"] = cause_of("new-one")["board"] == "fix-02-sqlcommon"
        cmd_cause(cz("new-one", board=""))
        cause_cmd["board '' removes it"] = cause_of("new-one")["board"] == ""
        # CI cards: a CI entry (class infra, override included, or kind fatal) joins a cause with status triaged; a
        # cause holds CI, flaky or state-leak entries only; the actionable verdict is for CI cards only
        for slug in ("env-x", "env-y", "leak-x"):
            cmd_cause(cz(slug, title="T", mechanism="M"))
        annotate_ci = {
            "refuses a CI entry not triaged": refused(cmd_annotate, an("^FATAL x#", cause="env-x"))
                                              and "cause" not in man("FATAL x#"),
            "refuses a triaged CI entry with no cause": refused(cmd_annotate, an("^FATAL x#", status="triaged"))
                                                        and man("FATAL x#").get("status", "new") == "new"}
        cmd_annotate(an("^FATAL x#", status="triaged", cause="env-x"))
        annotate_ci["a crash joins with status triaged in the same call"] = man("FATAL x#").get("cause") == "env-x"
        cmd_annotate(an("^C::t#", status="triaged", cause="env-x"))
        annotate_ci["an infra override on a test entry joins"] = man("C::t#").get("cause") == "env-x"
        annotate_ci["refuses an override alone that mixes the cause"] = (
            refused(cmd_annotate, an("^C::t#", override="flaky"))
            and man("C::t#").get("classification_override") == "infra")
        cmd_annotate(an("^A::t#", cause="dst"))
        annotate_ci["refuses a flaky entry in a CI cause"] = (refused(cmd_annotate, an("^A::t#", cause="env-x"))
                                                              and man("A::t#").get("cause") == "dst")
        annotate_ci["refuses a CI entry in a flaky cause"] = (
            refused(cmd_annotate, an("^D::t#", status="triaged", override="infra", cause="dst"))
            and "cause" not in man("D::t#"))
        annotate_ci["refuses a state leak in a flaky cause"] = (
            refused(cmd_annotate, an("^D::t#", status="triaged", override="state-leak", cause="dst"))
            and "cause" not in man("D::t#"))
        annotate_ci["refuses a triaged state leak with no cause"] = (
            refused(cmd_annotate, an("^D::t#", status="triaged", override="state-leak"))
            and man("D::t#").get("status", "new") == "new")
        cmd_annotate(an("^D::t#", status="triaged", override="state-leak", cause="leak-x"))
        annotate_ci["a state leak joins its own cause"] = man("D::t#").get("cause") == "leak-x"
        annotate_ci["refuses a flaky entry in a state-leak cause"] = (refused(cmd_annotate, an("^A::t#", cause="leak-x"))
                                                                      and man("A::t#").get("cause") == "dst")
        cmd_annotate(an("^D::t#", status="not-flaky"))
        annotate_ci["not-flaky on a state leak sets class real"] = man("D::t#").get("classification_override") == "real"
        actionable = {k: refused(cmd_cause, ns_) and cause_of(ns_.slug).get("actionable", "") == "" for k, ns_ in (
            ("refuses a flaky cause", cz("dst", actionable="no", by="me", why="w")),
            ("refuses yes without --why", cz("env-x", actionable="yes", by="me")),
            ("refuses no without --by", cz("env-x", actionable="no", why="w")),
            ("refuses --by without a verdict", cz("env-x", by="me")),
            ("refuses --why with the clear", cz("env-x", actionable="", why="w")))}
        import datetime as dt
        cmd_cause(cz("env-x", actionable="no", by=" me ", why=" runner image "))
        actionable["sets the four fields, the date by the command"] = {f: cause_of("env-x")[f] for f in ACTIONABLE_FIELDS} == {
            "actionable": "no", "actionable_by": "me", "actionable_why": "runner image",
            "actionable_on": dt.datetime.now(dt.timezone.utc).date().isoformat()}
        cmd_cause(cz("env-x", title="T2"))
        actionable["an edit keeps the verdict"] = cause_of("env-x")["actionable"] == "no"
        cmd_cause(cz("env-x", actionable=""))
        actionable["'' clears the four"] = {f: cause_of("env-x")[f] for f in ACTIONABLE_FIELDS} == no_verdict
        cmd_cause(cz("env-y", actionable="yes", by="me", why="w"))
        actionable["refuses a test entry in a cause with a verdict"] = (refused(cmd_annotate, an("^A::t#", cause="env-y"))
                                                                        and man("A::t#").get("cause") == "dst")
    cases = dict(cases, annotate_cause=None, annotate_verdict=None, cause_command=None, annotate_ci=None,
                 cause_actionable=None)
    if not all(annotate_ci.values()):
        failed.append("annotate_ci")
        print(f"FAIL annotate_ci: {[k for k, v in annotate_ci.items() if not v]}", file=sys.stderr)
    if not all(actionable.values()):
        failed.append("cause_actionable")
        print(f"FAIL cause_actionable: {[k for k, v in actionable.items() if not v]}", file=sys.stderr)
    if not all(verdict.values()):
        failed.append("annotate_verdict")
        print(f"FAIL annotate_verdict: {[k for k, v in verdict.items() if not v]}", file=sys.stderr)
    if not all(annotate_cause.values()):
        failed.append("annotate_cause")
        print(f"FAIL annotate_cause: {[k for k, v in annotate_cause.items() if not v]}", file=sys.stderr)
    if not all(cause_cmd.values()):
        failed.append("cause_command")
        print(f"FAIL cause_command: {[k for k, v in cause_cmd.items() if not v]}", file=sys.stderr)
    # cause_groups: the cards of groups.json from the records of both files
    def gr(test, group, board="", cause="", occ=1, last="2026-11-01", br=("b",)):
        return {"test": test, "sig": "s", "group": group, "board": board, "cause": cause, "occurrences": occ,
                "last_seen": last, "branches": list(br)}
    gcs = {"x": {"title": "X", "mechanism": "MX", "evidence": ["ex"], "fix_idea": "FX", "board": ""},
           "y": {"title": "Y", "mechanism": "MY", "evidence": [], "fix_idea": "", "board": "ux-2"},
           "z": {"title": "Z", "mechanism": "MZ", "evidence": [], "fix_idea": "", "board": ""},
           "w": {"title": "W", "mechanism": "MW", "evidence": [], "fix_idea": "", "board": "", "ticket": "T-2"}}
    cg = cause_groups([gr("X1", ["analyzed", ""], cause="x", occ=2, last="2026-11-05", br=("b2",)),
                       gr("X2", ["analyzed", ""], cause="x", occ=3, last="2026-11-03", br=("b1", "b2")),
                       gr("X3", ["others", "fixed"], cause="x", occ=9),
                       gr("Y1", ["board", ""], board="ux-2", cause="y", occ=1, last="2026-11-09"),
                       gr("Y2", ["board", ""], board="ux-2", occ=1, last="2026-11-02"),
                       gr("H1", ["board", ""], board="fix-1", occ=2, last="2026-11-07"),
                       gr("Z1", ["others", "fixed"], cause="z", occ=4),
                       gr("W1", ["analyzed", ""], cause="w", occ=2, last="2026-11-01"),
                       gr("T1", ["triaged", "flaky"], occ=7)],
                      gcs, "{slug}|{title}|{members}|{failures}|{dir}|{nope}|{ticket}", state_dir="flaky-scan/x")
    by = {g["id"]: g for g in cg}
    cause_group = {
        "cause card sums its members": (by.get("x", {}).get("failures"), by.get("x", {}).get("entries"),
                                        by.get("x", {}).get("members")) == (5, 2, ["X1#s", "X2#s"]),
        "last seen and branches over the members": (by.get("x", {}).get("last_seen"), by.get("x", {}).get("branches"))
                                                   == ("2026-11-05", ["b1", "b2"]),
        "record with no cause: card named after it": {k: by.get("fix-1", {}).get(k) for k in ("board", "group", "title", "prompt")}
                                                     == {"board": "fix-1", "group": ["board", ""], "title": "", "prompt": ""},
        "a cause holding a board takes its record's entries": by.get("y", {}).get("members") == ["Y1#s", "Y2#s"]
                                                              and by.get("y", {}).get("group") == ["board", ""] and "ux-2" not in by,
        "fixed member left out, card with no member dropped": "z" not in by and "X3#s" not in by.get("x", {}).get("members", []),
        "triaged records make no card": all("T1#s" not in g["members"] for g in cg),
        "order: failures, then last seen": [g["id"] for g in cg] == ["x", "y", "fix-1", "w"],
        "prompt filled for a cause with no board": by.get("x", {}).get("prompt") == "x|X|- `X1#s`\n- `X2#s`|5|flaky-scan/x|{nope}|none\n",
        "card and prompt carry the cause's ticket": (by.get("w", {}).get("ticket"), by.get("x", {}).get("ticket"))
                                                    == ("T-2", "") and by.get("w", {}).get("prompt", "").endswith("|T-2\n"),
        "no prompt on the board": by.get("y", {}).get("prompt") == "",
    }
    cases = dict(cases, cause_groups=None)
    st.done = len(cases)
    if not all(cause_group.values()):
        failed.append("cause_groups")
        print(f"FAIL cause_groups: {[k for k, v in cause_group.items() if not v]}; got {cg}", file=sys.stderr)
    # pending_work: what the board's Repos tab calls pending, from the merged rows
    def pw(group, name="groups.json", failures=2, board="", d="a"):
        row = {"dir": d, "group": group, "board": board, "failures": failures}
        return pending_work({"groups.json": [], "candidates.json": [], "others.json": [], name: [row]}).get(d, 0)
    pending = {
        "a cause with no record": pw(["analyzed", ""]) == 1,
        "not one that failed once, nor one with a record": (pw(["analyzed", ""], failures=1), pw(["board", ""], board="fix-1")) == (0, 0),
        "CI causes unless parked or held": [pw(["ci", s]) for s in ("torule", "repeat", "fix", "parked")]
                                           + [pw(["ci", "torule"], board="fix-1")] == [1, 1, 1, 0, 0],
        "entries to triage": [pw(["todo", s], "candidates.json") for s in ("flakysig", "unknown", "nocause")] == [1, 1, 1],
        "of the entries with no candidate file, CI ones and verdicts without a cause only": [
            pw(["todo", s], "others.json") for s in ("flakysig", "unknown", "ci", "nocause")] == [0, 0, 1, 1],
        "failures back after a fix, with a record or not": (pw(["regressed", "again"], "candidates.json", board="fix-1"),
                                                            pw(["regressed", "open"], "candidates.json")) == (1, 0),
    }
    cases = dict(cases, pending_work=None)
    st.done = len(cases)
    if not all(pending.values()):
        failed.append("pending_work")
        print(f"FAIL pending_work: {[k for k, v in pending.items() if not v]}", file=sys.stderr)
    # CI cards and state-leak cards: a CI card's state from its cause's verdict, the order, no fixer prompt; a
    # state-leak card's prompt gets the sentence of fixer-prompt.md; classify never sets class state-leak
    def cv(v="", on=""):
        return {"title": "C", "mechanism": "M", "board": "", "actionable": v, "actionable_by": "me" if v else "",
                "actionable_why": "w" if v else "", "actionable_on": on}
    ccs = {"rule": cv(), "fix": cv("yes", "2026-11-01"), "same-day": cv("no", "2026-11-05"),
           "after": cv("no", "2026-11-04"), "boarded": dict(cv(), board="fix-7"),
           "leak": {"title": "L", "mechanism": "M", "board": ""}, "flk": {"title": "F", "mechanism": "M", "board": ""}}
    ccg = cause_groups([gr("R1", ["ci", ""], cause="rule", occ=1, last="2026-11-01"),
                        gr("F1", ["ci", ""], cause="fix", occ=9, last="2026-11-05"),
                        gr("S1", ["ci", ""], cause="same-day", occ=8, last="2026-11-05T10:00:00Z"),
                        gr("A1", ["ci", ""], cause="after", occ=2, last="2026-11-05"),
                        gr("B1", ["ci", ""], board="fix-7", cause="boarded", occ=3, last="2026-11-02"),
                        dict(gr("L1", ["analyzed", ""], cause="leak", occ=1), **{"class": "state-leak"}),
                        dict(gr("K1", ["analyzed", ""], cause="flk", occ=1), **{"class": "flaky"})],
                       ccs, *fixer_template(), state_dir="flaky-scan/x")
    cby = {g["id"]: g for g in ccg}
    leak_sentence = fixer_template()[1]["state-leak"]
    ci_cards = {
        "no verdict: torule": cby.get("rule", {}).get("group") == ["ci", "torule"],
        "yes: fix": cby.get("fix", {}).get("group") == ["ci", "fix"],
        "no, last failure the verdict's day: parked": cby.get("same-day", {}).get("group") == ["ci", "parked"],
        "no, a failure the day after: repeat": cby.get("after", {}).get("group") == ["ci", "repeat"],
        "a ci card stays in ci with its board shown": cby.get("boarded", {}).get("group") == ["ci", "torule"]
                                                      and cby.get("boarded", {}).get("board") == "fix-7",
        "torule and repeat first, then failures": [g["id"] for g in ccg if g["group"][0] == "ci"]
                                                  == ["boarded", "after", "rule", "fix", "same-day"],
        "a ci card carries the verdict": {f: cby.get("after", {}).get(f) for f in ACTIONABLE_FIELDS}
                                         == {"actionable": "no", "actionable_by": "me", "actionable_why": "w",
                                             "actionable_on": "2026-11-04"},
        "no fixer prompt on a ci card": all(g["prompt"] == "" for g in ccg if g["group"][0] == "ci"),
        "card types": [cby.get(k, {}).get("type") for k in ("rule", "leak", "flk")] == ["ci", "state-leak", "flaky"],
        "the state-leak sentence is in the template file": "state leak" in leak_sentence and "{" not in leak_sentence,
        "a state-leak prompt gets the sentence": leak_sentence in cby.get("leak", {}).get("prompt", ""),
        "a flaky prompt does not": leak_sentence not in cby.get("flk", {}).get("prompt", leak_sentence)
                                   and "{type_note}" not in cby.get("flk", {}).get("prompt", "{type_note}"),
    }
    mci = merge_across_dirs({"candidates.json": [], "others.json": [
        dict(gr("S1", ["ci", ""], cause="same-day", last=last), dir=d, repo="o/r")
        for d, last in (("symfony", "2026-11-05"), ("pr", "2026-11-06"))], "groups.json": [
        dict(cby["same-day"], dir="symfony", id="symfony/same-day"), dict(cby["same-day"], dir="pr", id="pr/same-day",
                                                                          last_seen="2026-11-06")]},
                            ["pr", "symfony"], {"symfony"})["groups.json"]
    ci_cards["merged ci card: a failure in another dir after the verdict is a repeat"] = (
        [(g["id"], g["group"]) for g in mci] == [("symfony/same-day", ["ci", "repeat"])])
    leftover = classify("A::t", "test", [dict(mo("s1", 1, (0, 0)), excerpt="Failed asserting that two arrays are identical")])
    ci_cards["classify files leftover state as flaky, never state-leak"] = leftover == ("flaky", "ordering / leftover state")
    cases = dict(cases, ci_cards=None)
    st.done = len(cases)
    if not all(ci_cards.values()):
        failed.append("ci_cards")
        print(f"FAIL ci_cards: {[k for k, v in ci_cards.items() if not v]}; got {ccg}", file=sys.stderr)
    # board_merge: two state dirs merged; others/realsig apart; a dir with no out/candidates files is refused
    with tempfile.TemporaryDirectory() as fx:
        for name, repo, nreal in (("one", "a/one", 2), ("two", "b/two", 0)):
            os.makedirs(os.path.join(fx, name, "out", "candidates"))
            real = [{"repo": repo, "test": f"{name}::r{i}", "sig": "s", "group": ["others", "realsig"]} for i in range(nreal)]
            for n, recs in (("candidates.json", [{"repo": repo, "test": f"{name}::t", "sig": "s", "file": "f.md",
                                                  "cause": "c", "branches": ["b"]}]),
                            ("others.json", [{"repo": repo, "test": f"{name}::u", "sig": "s", "group": ["others", "cisig"]},
                                             *real, {"repo": repo, "test": f"{name}::v", "sig": "s"}]),
                            ("groups.json", [{"id": "fix-1", "members": [f"{name}::t#s"], "branches": ["b"]}])):
                write_records(os.path.join(fx, name, "out", "candidates", n), recs)
        bm, bm_real = board_merge([os.path.join(fx, "one"), os.path.join(fx, "two")])
        os.makedirs(os.path.join(fx, "three"))
        try:
            board_merge([os.path.join(fx, "three")])
            bm_missing = ""
        except SystemExit as ex:
            bm_missing = str(ex)
    bm_rows = {n: [board_row(r) for r in bm[n]] for n in BOARD_FILES}
    board_files = {
        "counts are the sums": [len(bm[n]) for n in BOARD_FILES] == [2, 4, 2],
        "every record names its dir": [r["dir"] for r in bm["others.json"]] == ["one", "one", "two", "two"],
        "records keep their repo": [r["repo"] for r in bm["candidates.json"]] == ["a/one", "b/two"],
        "card ids get the dir": [g["id"] for g in bm["groups.json"]] == ["one/fix-1", "two/fix-1"],
        "unread fields dropped": not any(k in r for rows in bm_rows.values() for r in rows for k in BOARD_DROPPED),
        "branches kept as their count": [r.get("branch_count") for n in ("candidates.json", "groups.json", "others.json")
                                         for r in bm_rows[n]] == [1, 1, 1, 1, None, None, None, None],
        "real bug records apart": len(bm_real) == 2 and not any(
            r.get("group") == ["others", "realsig"] for r in bm["others.json"]),
        "real bug records counted per dir and repo": realsig_counts(bm_real) == {("one", "a/one"): 2},
        "missing files name the dir and the all command": "three" in bm_missing and " all`" in bm_missing,
    }
    cases = dict(cases, board_files=None)
    st.done = len(cases)
    if not all(board_files.values()):
        failed.append("board_files")
        print(f"FAIL board_files: {[k for k, v in board_files.items() if not v]}", file=sys.stderr)
    # inherit_decisions_from: an entry with no decision of its own takes the sibling's (never saved here); an own
    # decision wins; annotate on an inherited field makes the decision its own; rebuild-check sees the sibling
    with tempfile.TemporaryDirectory() as fx:
        src, dst = os.path.join(fx, "src"), os.path.join(fx, "dst")
        for d, recs_ in ((src, (rec(11, "A::t", "boom"), rec(21, "B::t", "boom"))),
                         (dst, (rec(31, "A::t", "boom"), rec(41, "B::t", "boom"), rec(51, "C::t", "boom")))):
            os.makedirs(d)
            with open(os.path.join(d, "failures.jsonl"), "w", encoding="utf-8") as f:
                f.write("".join(json.dumps(r) + "\n" for r in recs_))
        jdump(os.path.join(src, "scan.json"), {})
        jdump(os.path.join(dst, "scan.json"), {"inherit_decisions_from": "src"})
        jdump(os.path.join(src, "causes.json"), {"c1": {"title": "T", "mechanism": "M", "evidence": [], "fix_idea": "", "board": ""}})
        for d in (src, dst):
            cmd_parse(argparse.Namespace(dir=d, repo=None))
        sid = lambda d, k: next(i for i in jload(os.path.join(d, "out", "backlog.json")) if i.startswith(k))
        mk = lambda d, k: argparse.Namespace(dir=d, match="^" + re.escape(sid(d, k)) + "$", status=None, owner=None,
                                             override=None, notes=None, append_notes=None, board=None, fixed_by=None,
                                             merged_at=None, fix_commit=None, all_sigs=False, cause=None)
        cmd_classify(argparse.Namespace(dir=src, repo=None))
        cmd_classify(argparse.Namespace(dir=dst, repo=None))
        cmd_annotate(argparse.Namespace(**{**vars(mk(src, "A::t#")), "status": "triaged", "override": "flaky", "cause": "c1"}))
        cmd_annotate(argparse.Namespace(**{**vars(mk(src, "B::t#")), "status": "wontfix", "owner": "me"}))
        cmd_annotate(argparse.Namespace(**{**vars(mk(dst, "B::t#")), "status": "not-flaky", "override": "real"}))
        cmd_classify(argparse.Namespace(dir=dst, repo=None))
        bl = jload(os.path.join(dst, "out", "backlog.json"))
        ea, eb, ec = (bl[sid(dst, k)] for k in ("A::t#", "B::t#", "C::t#"))
        stale = False
        with open(os.path.join(dst, "out", "STAMP"), encoding="utf-8") as f:
            stamp = f.read().strip()
        cmd_annotate(argparse.Namespace(**{**vars(mk(src, "A::t#")), "append_notes": "seen"}))
        stale = stamp != inputs_hash(argparse.Namespace(dir=dst))
        cmd_classify(argparse.Namespace(dir=dst, repo=None))
        cmd_candidates(argparse.Namespace(dir=dst, repo=None, kb=None))
        cand = {r["test"]: r for r in jload(os.path.join(dst, "out", "candidates", "candidates.json"))
                + jload(os.path.join(dst, "out", "candidates", "others.json"))}
        rebuild_same = rebuild_diff(dst) == []
        not_saved = sid(dst, "A::t#") not in (jload(os.path.join(dst, "manual.json"), {}) or {})
        cmd_annotate(argparse.Namespace(**{**vars(mk(dst, "A::t#")), "status": "fix-proposed"}))
        own = (jload(os.path.join(dst, "manual.json"), {}) or {}).get(sid(dst, "A::t#"), {})
    inherit = {
        "no decision here: the sibling's is taken": (ea["status"], ea["classification_override"], ea["cause"], ea.get("inherited_from"))
                                                    == ("triaged", "flaky", "c1", "src"),
        "an own decision wins": (eb["status"], eb["classification_override"], eb.get("inherited_from")) == ("not-flaky", "real", None),
        "no sibling decision: nothing taken": (ec["status"], ec.get("inherited_from")) == ("new", None),
        "inherited fields are not saved here": not_saved,
        "the sibling's manual.json is in the stamp": stale,
        "the sibling's cause keeps its card group": cand.get("A::t", {}).get("group") == ["analyzed", ""]
                                                    and cand.get("A::t", {}).get("inherited") == "src",
        "rebuild-check reads the sibling": rebuild_same,
        "annotate on an inherited field makes them all own": (own.get("status"), own.get("classification_override"), own.get("cause"))
                                                             == ("fix-proposed", "flaky", "c1"),
    }
    cases = dict(cases, inherit_decisions=None)
    st.done = len(cases)
    if not all(inherit.values()):
        failed.append("inherit_decisions")
        print(f"FAIL inherit_decisions: {[k for k, v in inherit.items() if not v]}", file=sys.stderr)
    # merge_across_dirs: one record per repo + test + sig, primary from the directory others inherit from; cards of
    # one board record merged, failures recounted from the merged records
    def mr(d, test, group, occ, last, first=None, jobs=0, repo="o/r", board=""):
        r = {"dir": d, "repo": repo, "test": test, "sig": "s", "group": group, "occurrences": occ, "last_seen": last,
             "branches": [d + "-b"], "board": board, "jobs": [{"date": f"2026-11-0{i + 1}", "url": f"{d}{i}"} for i in range(jobs)]}
        return dict(r, first_seen=first) if first else r
    mg = merge_across_dirs({
        "candidates.json": [mr("pr", "T1", ["todo", "flakysig"], 3, "2026-11-04", jobs=3),
                            mr("pr", "T2", ["triaged", "flaky"], 1, "2026-11-02", jobs=1),
                            mr("x", "T1", ["todo", "flakysig"], 1, "2026-11-01", repo="other/r", jobs=1)],
        "others.json": [mr("symfony", "T1", ["triaged", "flaky"], 2, "2026-11-03", first="2026-10-01", jobs=2),
                        mr("symfony", "T3", ["board", ""], 5, "2026-11-05", jobs=4, board="fix-1"),
                        mr("pr", "T3", ["board", ""], 4, "2026-11-06", jobs=1, board="fix-1"),
                        mr("symfony", "T4", ["analyzed", ""], 1, "2026-12-23", first="2026-12-23", jobs=1),
                        mr("pr", "T4", ["others", "fixed"], 5, "2026-10-02", first="2026-09-01", jobs=3),
                        mr("symfony", "T5", ["others", "fixed"], 1, "2026-10-01", jobs=1),
                        mr("pr", "T5", ["others", "fixed"], 2, "2026-10-02", jobs=1)],
        "groups.json": [{"dir": "pr", "id": "pr/fix-1", "board": "fix-1", "members": ["T3#s"], "failures": 4, "last_seen": "2026-11-06", "branches": ["pr-b"]},
                        {"dir": "symfony", "id": "symfony/fix-1", "board": "fix-1", "members": ["T3#s"], "failures": 5, "last_seen": "2026-11-05", "branches": ["symfony-b"]},
                        {"dir": "symfony", "id": "symfony/c4", "board": "", "members": ["T4#s"], "failures": 1, "last_seen": "2026-12-23", "branches": ["symfony-b"]}],
    }, ["pr", "symfony", "x"], {"symfony"})
    t1 = [r for n in ("candidates.json", "others.json") for r in mg[n] if r["test"] == "T1" and r["repo"] == "o/r"]
    t4, t5 = ([r for r in mg["others.json"] if r["test"] == t] for t in ("T4", "T5"))
    merge = {
        "a fixed copy of an open record does not count": [(r["dirs"], r["occurrences"], r["first_seen"], r["branches"], len(r["jobs"])) for r in t4]
                                                         == [(["symfony", "pr"], 1, "2026-12-23", ["symfony-b"], 1)],
        "fixed copies of a fixed record count": [r["occurrences"] for r in t5] == [3],
        "one record per signature and repo": len(t1) == 1 and sum(r["test"] == "T1" for r in mg["candidates.json"] + mg["others.json"]) == 2,
        "primary from the inherited-from dir, in its file": t1 and t1[0]["dir"] == "symfony" and t1[0] in mg["others.json"]
                                                           and t1[0]["group"] == ["triaged", "flaky"],
        "dirs, occurrences, dates and branches over the copies": t1 and (t1[0]["dirs"], t1[0]["occurrences"], t1[0]["last_seen"],
                                                                          t1[0]["first_seen"], t1[0]["branches"])
                                                                 == (["symfony", "pr"], 5, "2026-11-04", "2026-10-01", ["pr-b", "symfony-b"]),
        "others keep the 3 latest jobs": t1 and [j["url"] for j in t1[0]["jobs"]] == ["pr2", "symfony1", "pr1"],
        "a signature in one dir is left as it is": [r for r in mg["candidates.json"] if r["test"] == "T2"][0].get("dirs") is None,
        "cards of one board record merged, failures recounted": [(g["id"], g["failures"], g.get("dirs")) for g in mg["groups.json"]]
                                                                == [("symfony/fix-1", 9, ["symfony", "pr"]), ("symfony/c4", 1, None)],
    }
    cases = dict(cases, merge_across_dirs=None)
    st.done = len(cases)
    if not all(merge.values()):
        failed.append("merge_across_dirs")
        print(f"FAIL merge_across_dirs: {[k for k, v in merge.items() if not v]}; got {mg}", file=sys.stderr)
    # kb_patterns: table rows carry their line number (the candidate brief links the row, it no longer pastes it);
    # KNOWLEDGE.md keeps them in section 6, PATTERNS.md in section 1, which may end the file
    with tempfile.TemporaryDirectory() as fx:
        with open(os.path.join(fx, "KB.md"), "w", encoding="utf-8") as f:
            f.write("# KB\n## 6. Patterns\n| Signature | a | b |\n|---|---|---|\n| `Idle timeout reached for x` | y | z |\n## 7. Log\n")
        with open(os.path.join(fx, "P.md"), "w", encoding="utf-8") as f:
            f.write("# P\n## 1. Patterns\n| Signature | a | b |\n|---|---|---|\n| `cannot extend final class` | y | z |\n")
        kb_rows = kb_patterns(os.path.join(fx, "KB.md")) + kb_patterns(os.path.join(fx, "P.md"), "1")
        # pattern_rows: an analysis's rows are found in section 6 of KNOWLEDGE.md, in targets/<stack>/PATTERNS.md, or in both
        own = lambda kb_: [(pattern_label(f_, kb_), r_[3]) for f_, r_ in pattern_rows(kb_)
                           if f_ != os.path.abspath(default_patterns())]
        kb_old, kb_new = os.path.join(fx, "KB.md"), os.path.join(fx, "new", "KNOWLEDGE.md")
        os.makedirs(os.path.join(fx, "new", "targets", "acme"))
        with open(kb_new, "w", encoding="utf-8") as f:
            f.write("# KB\nno pattern table here\n")
        with open(os.path.join(fx, "new", "targets", "acme", "PATTERNS.md"), "w", encoding="utf-8") as f:
            f.write("# acme\n## 1. Patterns\n| Signature | a | b |\n|---|---|---|\n| `Malformed URL here` | y | z |\n")
        layouts = {"section 6": own(kb_old), "targets": own(kb_new)}
        with open(kb_new, "a", encoding="utf-8") as f:
            f.write("## 6. Patterns\n| Signature | a | b |\n|---|---|---|\n| `Idle timeout reached for x` | y | z |\n")
        layouts["both"] = own(kb_new)
        method_rows = len(pattern_rows(kb_old)) - 1
    if [(r[3], r[4]) for r in kb_rows] != [(["Idle timeout reached for x"], 5), (["cannot extend final class"], 5)]:
        failed.append("kb_patterns")
        print(f"FAIL kb_patterns: got {kb_rows}", file=sys.stderr)
    s6, acme = ("KB.md", ["Idle timeout reached for x"]), ("targets/acme/PATTERNS.md", ["Malformed URL here"])
    if layouts != {"section 6": [s6], "targets": [acme], "both": [("KNOWLEDGE.md", s6[1]), acme]} or method_rows < 1:
        failed.append("pattern_rows")
        print(f"FAIL pattern_rows: got {layouts}, {method_rows} method rows", file=sys.stderr)
    # the method's own table: 3 cells a row, no file name as a signature, and an escaped pipe that splits no cell
    own_rows = kb_patterns(default_patterns(), "1")
    with open(default_patterns(), encoding="utf-8") as f:
        table = f.read().split("\n## 1. ", 1)[1].split("\n## ", 1)[0]
    wide = [ln[:60] for ln in table.splitlines() if ln.startswith("|") and len(re.findall(r"(?<!\\)\|", ln)) != 4]
    files_ = [f_ for r in own_rows for f_ in r[3] if f_.endswith(".md")]
    clock = next((r for r in own_rows if "createFromFormat()" in r[0]), ("", ""))
    if wide or files_ or not clock[0].endswith("`|`)") or not clock[1].startswith("a second boundary"):
        failed.append("method_patterns")
        print(f"FAIL method_patterns: not 3 cells {wide}, file names {files_}, clock row {clock[:2]}", file=sys.stderr)
    # note_named: the whole record id, never the number of another stack's record
    named = [note_named(ln, b) for ln, b in (("# fix-02: A::t", "fix-02"), ("# lw-02: A::t", "lw-02"), ("# fix #40: A::t", "fix-40"),
                                             ("# A repro (DST, fix-25)", "fix-25"), ("# lw-02: A::t", "fix-02"), ("# fix-02: A::t", "lw-02"),
                                             ("# fix-02-sqlcommon: A::t", "fix-02"), ("# fix #400: A::t", "fix-40"), ("# A::t", ""))]
    if named != [True] * 4 + [False] * 5:
        failed.append("note_named")
        print(f"FAIL note_named: got {named}", file=sys.stderr)
    cases = dict(cases, manual_json=None, untracked_derived=None, kb_patterns=None, pattern_rows=None, method_patterns=None,
                 note_named=None)
    st.done = len(cases)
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
    st.done = len(cases)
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
    st.done = len(cases)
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
    st.done = len(cases)
    if got != ["a", "b", "g"] or single_branch_noise(its, {9}, 0):
        failed.append("single_branch_noise")
        print(f"FAIL single_branch_noise: expected ['a', 'b', 'g'], got {got}", file=sys.stderr)
    # link: pace from the API headers (Pacer), one query per term, repo-level cache over the old per-dir ones,
    # links_searched, entries with no candidate file skipped
    clock = [1000.0]

    def fake_sleep(d):
        clock[0] += d

    def pacer_gap(floor, headers):
        pc = Pacer(floor, clock=lambda: clock[0], sleep=fake_sleep)
        pc.update(headers)
        return round(pc.next_at - clock[0], 2)
    rl = {"x-ratelimit-remaining": "29", "x-ratelimit-reset": str(clock[0] + 60)}
    pace = {
        "fresh window: the floor": pacer_gap(SEARCH_FLOOR, rl) == SEARCH_FLOOR,
        "--sleep is a floor too": pacer_gap(6.0, rl) == 6.0,
        "few calls left: spread over the window": pacer_gap(SEARCH_FLOOR, dict(rl, **{"x-ratelimit-remaining": "5"})) == 12.0,
        "none left: wait for the reset": pacer_gap(SEARCH_FLOOR, dict(rl, **{"x-ratelimit-remaining": "0"})) == 61.0,
        "no headers: the floor": pacer_gap(SEARCH_FLOOR, {}) == SEARCH_FLOOR,
    }
    real_gh, real_search, real_pacer = gh, gh_search, Pacer
    globals()["gh"] = lambda *a, **k: ('HTTP/2.0 200 OK\r\nX-Ratelimit-Remaining: 7\r\nX-Ratelimit-Reset: 99\r\n\r\n'
                                       '{"items": [{"number": 5, "title": "t", "state": "open", "created_at": "2026-01-02T00:00:00Z",'
                                       ' "pull_request": {"url": "u"}}, {"number": 4, "title": "i", "state": "closed",'
                                       ' "created_at": "2026-01-01T00:00:00Z"}]}')
    try:
        parsed = gh_search("repo:o/r x")
    finally:
        globals()["gh"] = real_gh
    pace["gh -i output: items and headers"] = (parsed[0][0]["pr"], parsed[0][1]["pr"], parsed[1]["x-ratelimit-remaining"]) == (True, False, "7")
    calls = []

    def fake_search(q, per_page=20):
        calls.append(q)
        found = {"testNoise": [{"number": 31, "title": "Fix testNoise", "state": "closed", "created_at": "2026-11-01T0", "pr": True}]}
        return found.get(q.rsplit(" ", 1)[-1], []), {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(clock[0] + 30)}
    with tempfile.TemporaryDirectory() as root:
        fx, sib, oth = (os.path.join(root, n) for n in ("x", "sib", "oth"))

        def lrec(job, key, branch):
            return {"run_id": job, "job_id": job, "job": "Unit", "branch": branch, "workflow": "unit-tests.yml",
                    "event": "push", "sha": f"sha{job}", "date": "2026-11-02", "key": key, "kind": "test",
                    "section": "failure", "excerpt": "boom", "component": "src/X"}
        os.makedirs(fx)
        with open(os.path.join(fx, "failures.jsonl"), "w", encoding="utf-8") as f:
            for r in (lrec(1, "N\\ATest::testOld", "7.4"), lrec(2, "N\\BTest::testShared", "8.0"), lrec(3, "N\\CTest::testNew", "7.4"),
                      lrec(4, "N\\DTest::testNoise", "x:p"), lrec(5, "N\\ETest::testDone", "7.4"),
                      lrec(6, "N\\FTest::testMore", "7.4"), lrec(7, "N\\GTest::testNew", "8.0"),
                      lrec(8, "N\\HTest::testMore", "7.4")):
                f.write(json.dumps(r) + "\n")
        done_id = "N\\ETest::testDone#" + sig_of("test", "boom")
        leak_id = "N\\HTest::testMore#" + sig_of("test", "boom")
        jdump(os.path.join(fx, "scan.json"), {"repo": "o/r", "candidate_min_branches": 2})
        jdump(os.path.join(fx, "manual.json"), {done_id: {"links_searched": "2026-12-01"},
                                                leak_id: {"classification_override": "state-leak"}})
        jdump(os.path.join(sib, "scan.json"), {"repo": "o/r"})
        jdump(os.path.join(oth, "scan.json"), {"repo": "o/z"})
        it_ = {"number": 11, "title": "old issue", "state": "open", "created_at": "2026-10-01T0", "pr": False}
        jdump(search_cache_file(os.path.join(fx, "cache", "search"), "repo:o/r is:issue testOld"), [it_])
        jdump(search_cache_file(os.path.join(fx, "cache", "search"), "repo:o/r is:pull-request testOld"),
              [dict(it_, number=12, pr=True)])
        jdump(search_cache_file(os.path.join(sib, "cache", "search"), "repo:o/r testShared"), [dict(it_, number=21)])
        jdump(search_cache_file(os.path.join(oth, "cache", "search"), "repo:o/r testNew"), [dict(it_, number=41)])
        ns = argparse.Namespace(dir=fx, repo=None, classes=list(LINK_CLASSES), refresh=False, quick=True, match=None,
                                sleep=None, all_entries=False, dry_run=False)
        globals().update(gh_search=fake_search, Pacer=lambda floor: real_pacer(floor, clock=lambda: clock[0], sleep=fake_sleep))
        global REPO
        repo0, REPO = REPO, "o/r"
        try:
            cmd_classify(ns)
            t0 = clock[0]
            cmd_link(ns)
            run1, waited = list(calls), clock[0] - t0
            bl = jload(os.path.join(fx, "out", "backlog.json"))
            lk = {e["key"].split("::")[1]: ([l["number"] for l in e["links"]], e.get("links_searched")) for e in bl.values()}
            leak_searched = bl[leak_id].get("links_searched")
            run1_shared = sorted(os.listdir(os.path.join(root, ".cache", "search", "o_r")))
            cmd_link(argparse.Namespace(**{**vars(ns), "all_entries": True}))
            run2 = calls[len(run1):]
            cmd_link(ns)
            run3 = calls[len(run1) + len(run2):]
            calls_before_dry = len(calls)
            cmd_link(argparse.Namespace(**{**vars(ns), "refresh": True, "match": "testNew", "dry_run": True}))
            dry = calls[calls_before_dry:]
            cmd_link(argparse.Namespace(**{**vars(ns), "refresh": True, "match": "testNew"}))
            run4 = calls[calls_before_dry:]
            man = jload(os.path.join(fx, "manual.json"))
        finally:
            globals().update(gh_search=real_search, Pacer=real_pacer)
            REPO = repo0
    today = time.strftime("%Y-%m-%d", time.gmtime())
    link = {
        "one query per term, no is: qualifier": run1 == ["repo:o/r testNew", "repo:o/r testMore"],
        "a state-leak entry is searched by default": leak_searched == today,
        "old two-query cache read (issue + PR)": lk.get("testOld") == ([12, 11], today),
        "old cache of a sibling dir of the same repo read": lk.get("testShared") == ([21], today),
        "another repo's dir not read": lk.get("testNew") == ([], today),
        "searches and old caches land in the repo cache": run1_shared == ["repo_o_r_testMore.json", "repo_o_r_testNew.json",
                                                                         "repo_o_r_testOld.json", "repo_o_r_testShared.json"],
        "no candidate file: skipped unless --all-entries": "testNoise" not in [q[-9:] for q in run1] and run2 == ["repo:o/r testNoise"],
        "paced from the headers (0 left: waits for the reset)": 30 < waited < 40,
        "links_searched: a 0-link entry is not searched again": run3 == [] and lk.get("testDone") == ([], "2026-12-01"),
        "links_searched saved in manual.json": sum("links_searched" in m for m in man.values()) == 8,
        "--refresh searches again past the cache, a term shared by two entries once": run4 == ["repo:o/r testNew"],
        "--refresh --dry-run searches nothing": dry == [],
        "a data set holding :: is not searched, nor splits the key": search_terms(
            {"key": "A\\FooTest::testX@Bar::BAZ (#3)"}) == ["testX", "FooTest"]
        and search_terms({"key": "A\\FooTest::testX@set"}) == ["testX", "FooTest"],
        "a message key: its Class::method, else no crash on `@` or `::`": [search_terms({"key": k}) for k in (
            "FATAL Declaration of A\\Mock@anonymous::query(string $sql", "PHPUNIT-ERROR FooTest::testX",
            "PHPUNIT-ERROR ?::testX", "CI-ERROR undefined method It<int, A\\B>::current().",
            "CI-ERROR user@host: ::error:: no test")] == [
                ["query", "Mock"], ["testX", "FooTest"], ["testX"], ["current", "B"], []],
    }
    urls = {"https://h.example/log?sig=secret": "h.example", "http://[::1?sig=secret": "?", "http://[::1]:80/x": "::1"}
    cases = dict(cases, scrub=None)
    st.done = len(cases)
    if {u: scrub(f"a {u} b") for u in urls} != {u: f"a {h} b" for u, h in urls.items()}:
        failed.append("scrub")
        print(f"FAIL scrub: {[scrub(u) for u in urls]}", file=sys.stderr)
    cases = dict(cases, link_pacing=None, link_search=None)
    st.done = len(cases)
    if not all(pace.values()):
        failed.append("link_pacing")
        print(f"FAIL link_pacing: {[k for k, v in pace.items() if not v]}", file=sys.stderr)
    if not all(link.values()):
        failed.append("link_search")
        print(f"FAIL link_search: {[k for k, v in link.items() if not v]}; calls {calls}, links {lk}", file=sys.stderr)
    # collect: logs fetched --jobs at a time, written in run then job order, save_run last per run; an interrupted
    # collect keeps the runs it finished and resumes after them
    import threading
    lock, busy, order = threading.Lock(), [0, 0], []

    class Boom(Exception):
        pass

    def fake_gh(*argv, raw=False, fail=()):
        path = next(a for a in argv if a.startswith(("repos/", "rate_limit")))
        if "/actions/workflows/" in path:
            return "\n".join(json.dumps({"id": i, "head_branch": "7.4", "event": "push", "path": ".github/workflows/u.yml",
                                         "head_sha": "abc", "created_at": "2026-11-02T00:00:00Z", "conclusion": "failure"})
                             for i in (103, 101, 102))
        if path.endswith("/logs"):
            jid = int(path.split("/")[-2])
            with lock:
                busy[0] += 1
                busy[1] = max(busy[1], busy[0])
            time.sleep(0.03)
            with lock:
                busy[0] -= 1
            if jid in fail:
                raise Boom() if jid == 1021 else RuntimeError("410 Gone")
            return f"log {jid}\n"
        if "/jobs" in path:
            rid = int(path.split("/runs/")[1].split("/")[0])
            order.append(("list", rid))
            return "\n".join(json.dumps({"id": rid * 10 + k, "name": f"j{k}", "conclusion": "success" if k == 3 else "failure"})
                             for k in (1, 2, 3))
        return "{}"
    real_save_job, real_save_run = save_job, save_run
    globals().update(save_job=lambda a, rid, jid, *x, **k: (order.append(("job", jid)), real_save_job(a, rid, jid, *x, **k)),
                     save_run=lambda a, r: (order.append(("run", r["id"])), real_save_run(a, r)))
    col = {}
    try:
        with tempfile.TemporaryDirectory() as fx:
            jdump(os.path.join(fx, "scan.json"), {})
            cn = argparse.Namespace(dir=fx, since="2026-11-01", until="2026-11-02", workflows=["u.yml"], events=["push"],
                                    branches=[], refresh=False, force=False, all_runs=False, reruns=False, jobs=4, skip_branches=[])
            globals()["gh"] = lambda *a, **k: fake_gh(*a, **k, fail=(1022,))
            cmd_collect(cn)
            got = [x for x in order if x[0] != "list"]
            col["written in run, then job order; save_run last"] = got == [
                ("job", 1011), ("job", 1012), ("run", 101), ("job", 1021), ("run", 102), ("job", 1031), ("job", 1032), ("run", 103)]
            col["--jobs 4: logs fetched in parallel"] = busy[1] > 1
            col["a failed log is skipped, its run saved"] = os.path.exists(os.path.join(fx, "cache", "runs", "102.json"))
            col["collect marks its logs full"] = (jload(os.path.join(fx, "cache", "jobs", "1011.json")) or {}).get("full") is True
        with tempfile.TemporaryDirectory() as fx:
            jdump(os.path.join(fx, "scan.json"), {})
            del order[:]
            busy[1] = 0
            globals()["gh"] = lambda *a, **k: fake_gh(*a, **k, fail=(1021,))
            try:
                cmd_collect(argparse.Namespace(**{**vars(cn), "dir": fx, "jobs": 1}))
            except Boom:
                pass
            col["--jobs 1: one call at a time"] = busy[1] == 1
            col["interrupted: finished runs kept, the rest not"] = sorted(glob.glob(os.path.join(fx, "cache", "runs", "*"))) == [
                os.path.join(fx, "cache", "runs", "101.json")]
            del order[:]
            globals()["gh"] = lambda *a, **k: fake_gh(*a, **k)
            cmd_collect(argparse.Namespace(**{**vars(cn), "dir": fx}))
            col["resumed after the finished runs"] = [x for x in order if x[0] != "job"] == [
                ("list", 102), ("list", 103), ("run", 102), ("run", 103)]
    finally:
        globals().update(gh=real_gh, save_job=real_save_job, save_run=real_save_run)
    cases = dict(cases, collect_parallel=None)
    st.done = len(cases)
    if not all(col.values()):
        failed.append("collect_parallel")
        print(f"FAIL collect_parallel: {[k for k, v in col.items() if not v]}; order {order}", file=sys.stderr)
    # collect with GraphQL job lists and log zips: one zip call per run attempt with 2+ failed logs, a job not found once
    # in the zip fetched alone, a failed zip -> job by job, a GhRetryable log -> run not saved; logs as gh would give them
    import io
    import zipfile

    def mkzip(files):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            for n, c in files.items():
                z.writestr(n, c)
        return b.getvalue()

    calls = []

    def fake_gh_zip(*argv, raw=False):
        if argv[0] == "graphql":
            ids = [a.split("=", 1)[1] for a in argv if a.startswith("ids[]=")]
            calls.append(("graphql", tuple(ids)))
            return json.dumps({"data": {"nodes": [
                {"databaseId": 201, "checkSuite": {"checkRuns": {"pageInfo": {"hasNextPage": False}, "nodes": [
                    {"databaseId": 2011, "name": "T 1/2"}, {"databaseId": 2012, "name": "T 2/2"},
                    {"databaseId": 2013, "name": "Other"}]}}},
                {"databaseId": 202, "checkSuite": {"checkRuns": {"pageInfo": {"hasNextPage": True}, "nodes": []}}}]}})
        path = next(a for a in argv if a.startswith("repos/"))
        calls.append(path.split("/actions/", 1)[1])
        if "/actions/workflows/" in path:
            return "\n".join(json.dumps({"id": i, "head_branch": "7.4", "event": "push", "path": ".github/workflows/u.yml",
                                         "head_sha": "abc", "created_at": "2026-11-02T00:00:00Z", "conclusion": "failure",
                                         "run_attempt": a, **({"node_id": f"N{i}"} if n else {})})
                             for i, a, n in ((201, 1, True), (202, 2, True), (203, 1, False)))
        if path.endswith("/attempts/1/logs") and "/runs/201/" in path:
            return mkzip({"0_T 1_2.txt": b"a\r\nb\rc\n", "T 1_2/system.txt": b"x", "1_T 2_2.txt": b"t2\n",
                          "2_Other.txt": b"o", "3_Other.txt": b"o"})
        if path.endswith("/attempts/2/logs"):
            raise GhRetryable("quota")
        if path.endswith("/attempts/1/logs"):
            return b"not a zip"
        if path.endswith("/logs"):
            jid = int(path.split("/")[-2])
            if jid == 2022:
                raise GhRetryable("rate limit")
            return f"log {jid}\n"
        if "/jobs" in path:
            rid = int(path.split("/runs/")[1].split("/")[0])
            return "\n".join(json.dumps({"id": rid * 10 + k, "name": f"j{k}", "conclusion": "failure"}) for k in (1, 2))
        return "{}"
    zc = {}
    try:
        with tempfile.TemporaryDirectory() as fx:
            jdump(os.path.join(fx, "scan.json"), {})
            globals()["gh"] = fake_gh_zip
            cmd_collect(argparse.Namespace(**{**vars(cn), "dir": fx}))
            lg = lambda j: gzip.open(os.path.join(fx, "cache", "logs", f"{j}.log.gz"), "rb").read().decode()  # no newline translation
            zc["one GraphQL query for the runs with a node_id"] = [c for c in calls if c[0] == "graphql"] == [
                ("graphql", ("N201", "N202"))]
            zc["jobs listed over REST only for the rest"] = sorted(c for c in calls if isinstance(c, str) and "/jobs?" in c) == [
                "runs/202/jobs?filter=latest&per_page=100", "runs/203/jobs?filter=latest&per_page=100"]
            zc["one zip call per run attempt"] = sorted(c for c in calls if isinstance(c, str) and c.startswith("runs/") and
                                                        c.endswith("/logs")) == ["runs/201/attempts/1/logs",
                                                                                "runs/202/attempts/2/logs",
                                                                                "runs/203/attempts/1/logs"]
            zc["jobs fetched alone: ambiguous in the zip, failed zips"] = sorted(
                c for c in calls if isinstance(c, str) and c.startswith("jobs/")) == [
                "jobs/2013/logs", "jobs/2021/logs", "jobs/2022/logs", "jobs/2031/logs", "jobs/2032/logs"]
            zc["zip log stored as gh text gives it"] = lg(2011) == "a\nb\nc\n" and lg(2012) == "t2\n"
            zc["fallback log stored"] = lg(2013) == "log 2013\n" and lg(2031) == "log 2031\n"
            zc["GhRetryable log: run not saved, the rest is"] = sorted(
                os.path.basename(x) for x in glob.glob(os.path.join(fx, "cache", "runs", "*"))) == ["201.json", "203.json"]
            zc["progress says retry later"] = "202: 1 logs, 1 errors, retry later" in open(
                os.path.join(fx, "cache", "collect-progress.log")).read()
    finally:
        globals()["gh"] = real_gh
    zc.update(selftest_list_runs())
    # gh(): a primary rate limit waits for the reset, 5xx retried then GhRetryable, 404 permanent
    real_run, real_sleep, real_flag = subprocess.run, time.sleep, _GH_ESCAPE_FLAG
    slept, answers = [], []

    def fake_run(cmd, **k):
        if cmd[:3] == ["gh", "api", "rate_limit"]:
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"remaining": 0, "reset": int(time.time()) + answers[0]}), "")
        code, err = answers[1].pop(0)
        return subprocess.CompletedProcess(cmd, code, "ok" if not code else "", err)
    try:
        globals()["_GH_ESCAPE_FLAG"] = []
        subprocess.run, time.sleep = fake_run, lambda s: slept.append(s)
        answers[:] = [100, [(1, "gh: API rate limit exceeded for user ID 1. (HTTP 403)"), (0, "")]]
        zc["primary limit: waits for the reset, then succeeds"] = real_gh("repos/o/r") == "ok" and 100 <= slept[-1] <= 106
        answers[:] = [GH_MAX_WAIT + 100, [(1, "gh: API rate limit exceeded (HTTP 403)")]]
        try:
            real_gh("repos/o/r")
            zc["reset too far: GhRetryable"] = False
        except GhRetryable:
            zc["reset too far: GhRetryable"] = True
        answers[:] = [0, [(1, "gh: HTTP 502")] * 6]
        try:
            real_gh("repos/o/r")
            zc["5xx: GhRetryable after the retries"] = False
        except GhRetryable:
            zc["5xx: GhRetryable after the retries"] = True
        answers[:] = [0, [(1, "gh: Not Found (HTTP 404)")]]
        try:
            real_gh("repos/o/r")
            zc["404: permanent RuntimeError"] = False
        except GhRetryable:
            zc["404: permanent RuntimeError"] = False
        except RuntimeError:
            zc["404: permanent RuntimeError"] = True
    finally:
        subprocess.run, time.sleep = real_run, real_sleep
        globals()["_GH_ESCAPE_FLAG"] = real_flag
    cases = dict(cases, collect_zip=None)
    st.done = len(cases)
    if not all(zc.values()):
        failed.append("collect_zip")
        print(f"FAIL collect_zip: {[k for k, v in zc.items() if not v]}; calls {calls}", file=sys.stderr)
    # resolve --full-logs --parallel: same resolve.json, RESOLVE.md and cache as a sequential run; logs saved in job order
    saved, busy[:], netcalls = [], [0, 0], []

    def fake_gh_resolve(*argv, raw=False):
        path = argv[-1]
        netcalls.append(path)
        if path.endswith("/annotations"):
            return "[]"
        jid = int(path.split("/")[-2])
        with lock:
            busy[0] += 1
            busy[1] = max(busy[1], busy[0])
            first = gate["calls"] < 4
            gate["calls"] += 1
        if gate["barrier"] and first:
            gate["barrier"].wait()  # the first 4 downloads of the parallel run are in flight together: peak 4
        time.sleep(0.03 if jid % 2 else 0.01)  # odd jobs finish last
        with lock:
            busy[0] -= 1
        if jid == 703:
            raise RuntimeError("410 Gone")
        return f"There was 1 failure:\n\n1) Foo\\BarTest::test{jid}\nboom {jid}\n"
    res, peaks, gate = {}, {}, {"barrier": None, "calls": 0}
    globals().update(gh=fake_gh_resolve,
                     save_job=lambda a, rid, jid, *x, **k: (saved.append(jid), real_save_job(a, rid, jid, *x, **k)))
    try:
        for n in (1, 4):
            with tempfile.TemporaryDirectory() as fx:
                jdump(os.path.join(fx, "scan.json"), {})
                with open(os.path.join(fx, "failures.jsonl"), "w", encoding="utf-8") as f:
                    for jid in range(706, 700, -1):
                        f.write(json.dumps({"run_id": 70, "job_id": jid, "job": f"j{jid}", "branch": "7.4", "workflow": "u.yml",
                                            "kind": "unattributed", "key": f"UNATTRIBUTED j{jid}", "excerpt": ""}) + "\n")
                del saved[:]
                busy[1] = 0
                rn = argparse.Namespace(dir=fx, jobs=None, log_urls=None, no_gh=False, full_logs=True,
                                        skip_branches=[], parallel=n, refetch=False)
                gate.update(barrier=threading.Barrier(4, timeout=5) if n == 4 else None, calls=0)
                cmd_resolve(rn)
                gate["barrier"] = None
                res[n] = (jload(os.path.join(fx, "resolve.json")), open(os.path.join(fx, "RESOLVE.md"), encoding="utf-8").read(),
                          {os.path.relpath(x, fx): open(x, "rb").read() if x.endswith(".json") else read_log(argparse.Namespace(dir=fx), int(os.path.basename(x).split(".")[0]))
                           for x in sorted(glob.glob(os.path.join(fx, "cache", "*", "*")))}, list(saved))
                peaks[n] = busy[1]
                if n == 4:  # again: the full logs stored by the first run are reused, unless --refetch
                    first, metas = jload(os.path.join(fx, "resolve.json")), {}
                    del netcalls[:]
                    cmd_resolve(rn)
                    again = (list(netcalls), jload(os.path.join(fx, "resolve.json")))
                    meta = os.path.join(fx, "cache", "jobs", "702.json")
                    jdump(meta, {k: v for k, v in jload(meta).items() if k != "full"})  # a meta written before the marker
                    del netcalls[:]
                    cmd_resolve(rn)
                    legacy = (list(netcalls), jload(meta).get("full"), jload(os.path.join(fx, "resolve.json")))
                    del netcalls[:]
                    cmd_resolve(argparse.Namespace(**{**vars(rn), "refetch": True}))
                    refetch = (len([c for c in netcalls if c.endswith("/logs")]), jload(os.path.join(fx, "resolve.json")))
    finally:
        globals().update(gh=real_gh, save_job=real_save_job)
    rsv = {
        "same resolve.json, RESOLVE.md and cache as sequential": res[1][:3] == res[4][:3] and len(res[1][2]) == 16,
        "logs saved in job order": res[4][3] == [701, 702, 704, 705, 706],
        "--parallel 4: in parallel, 1: one at a time": peaks == {1: 1, 4: 4},
        "a failed download is a row, not an abort": [r["source"] for r in res[4][0]] == ["full log"] * 2 + ["none"] + ["full log"] * 3,
        "second run: full logs reused, no log call, same resolve.json": [c.split("/")[-2] for c in again[0] if c.endswith("/logs")]
                                                                       == ["703"] and again[1] == first,
        "a meta without the full marker: downloaded once, then marked": sorted(c.split("/")[-2] for c in legacy[0] if c.endswith("/logs"))
            == ["702", "703"] and legacy[1] is True and legacy[2] == first,
        "--refetch downloads them all again": refetch == (6, first),
    }
    cases = dict(cases, resolve_parallel=None)
    st.done = len(cases)
    if not all(rsv.values()):
        failed.append("resolve_parallel")
        print(f"FAIL resolve_parallel: {[k for k, v in rsv.items() if not v]}; saved {res[4][3]}, peaks {peaks}", file=sys.stderr)
    # collect: PR base lookups (pulls?head=) --jobs at a time, one per label; same bases and cache/prs/ as sequential
    def fake_gh_pulls(*argv, raw=False):
        label = next(a for a in argv if a.startswith("head="))[5:]
        with lock:
            netcalls.append(label)
            busy[0] += 1
            busy[1] = max(busy[1], busy[0])
        if label == "a:x0":
            a_in.set()
        if label == "c:x2":
            a_in.wait(5)  # a:x0 is in flight, so the peak is at least 2
        else:
            c_done.wait(5)  # the others wait for c:x2, submitted third, to finish first
        with lock:
            busy[0] -= 1
            finished.append(label)
        if label == "c:x2":
            c_done.set()
            raise RuntimeError("404 Not Found")
        return "\n".join(json.dumps({"number": n, "base": f"{n}.4", "created_at": f"2026-11-0{n}T00:00:00Z"})
                         for n in (3, 1, 2) if label != "c:x1" or n == 1)
    prb, finished, a_in, c_done = {}, [], threading.Event(), threading.Event()
    globals()["gh"] = fake_gh_pulls
    try:
        mk = [{"event": "pull_request", "head_branch": f"x{k % 5}", "head_repository": {"owner": {"login": "abc"[k % 3]}},
               "created_at": f"2026-11-0{1 + k % 4}T12:00:00Z"} for k in range(30)] + [{"event": "push", "head_branch": "7.4"}]
        for n in (1, 4):
            with tempfile.TemporaryDirectory() as fx:
                del netcalls[:], finished[:]
                busy[:] = [0, 0]
                for ev in (a_in, c_done):  # sequential: nobody waits
                    (ev.set if n == 1 else ev.clear)()
                got = add_bases(argparse.Namespace(dir=fx, jobs=n), json.loads(json.dumps(mk)))
                prb[n] = ([r.get("base") for r in got], {os.path.basename(x): open(x, "rb").read()
                                                          for x in sorted(glob.glob(os.path.join(fx, "cache", "prs", "*")))},
                          sorted(netcalls), busy[1], finished[0])
        globals()["gh"] = lambda *argv, raw=False: json.dumps(
            {"number": 1, "base": "7.4" if "head=abc:fix/foo" in argv else "6.4", "created_at": "2026-11-01T00:00:00Z"})
        with tempfile.TemporaryDirectory() as fx:
            got = add_bases(argparse.Namespace(dir=fx, jobs=1), [
                {"event": "pull_request", "head_branch": b, "head_repository": {"owner": {"login": "abc"}}, "created_at": ""}
                for b in ("fix/foo", "fix_foo")])
            twins = ([r["base"] for r in got], sorted(os.listdir(os.path.join(fx, "cache", "prs"))))
        with tempfile.TemporaryDirectory() as fx:  # parallel writers of one path
            try:
                list(ordered_map(lambda k: jdump(os.path.join(fx, "same.json"), [k]), range(400), 8))
                jd = (jload(os.path.join(fx, "same.json")), os.listdir(fx))
            except OSError as e:
                jd = (None, repr(e))
    finally:
        globals()["gh"] = real_gh
    pb = {
        "abc:fix/foo and abc:fix_foo: one file and one base each": twins[0] == ["7.4", "6.4"] and len(twins[1]) == 2
            and all(re.fullmatch(r"abc_fix_foo-[0-9a-f]{8}\.json", x) for x in twins[1]),
        "parallel writers of one path: no crash, one whole write kept, no temp file left": jd[1] == ["same.json"]
            and jd[0] in [[k] for k in range(400)],
        "same bases and cache/prs/ as sequential": prb[1][:3] == prb[4][:3] and len(prb[1][1]) == 14,
        "one call per label": len(prb[4][2]) == len(set(prb[4][2])) == 15,
        "--jobs 4: in parallel, 1: one at a time": (prb[1][3], prb[4][3] > 1) == (1, True),
        "--jobs 4: a later label finished first": (prb[1][4], prb[4][4]) == ("a:x0", "c:x2"),
        "latest PR opened before the run; None for a failed lookup or a push": prb[1][0][:4] == ["1.4", "2.4", None, "3.4"]
            and prb[1][0][11] == "1.4" and prb[1][0][-1] is None,
    }
    cases = dict(cases, collect_pr_base=None)
    st.done = len(cases)
    if not all(pb.values()):
        failed.append("collect_pr_base")
        print(f"FAIL collect_pr_base: {[k for k, v in pb.items() if not v]}; {prb[1][0][:6]} {prb[4][2]}", file=sys.stderr)
    # parse cache key: kept across an edit outside the parser code, dropped across one inside it
    with open(os.path.abspath(__file__), encoding="utf-8") as f:
        me = f.read()
    k0 = parser_source_key(me)

    def edited(anchor_, add):
        assert me.count(anchor_) == 1, anchor_
        return parser_source_key(me.replace(anchor_, anchor_ + add))
    pk = {
        "kept: classify, report, collect edited": k0 == edited("def cmd_classify(args):\n", "    pass\n")
            == edited("def cmd_report(args):\n", "    pass\n") == edited("def pr_list(args, label):\n", "    pass\n"),
        "kept: an unrelated constant added, a comment in a parser, a call in the __main__ guard":
            k0 == parser_source_key(me + "\n\nX_UNUSED = 1\n") == edited("def clean(line):\n", "    # note\n")
            == edited('if __name__ == "__main__":\n', "    print('x')\n"),
        "dropped: a parser, a regex, a helper, the config hook edited": len({k0,
            edited("\ndef parse_phpunit(lines, comps, opts):\n", "    pass\n"), edited("\ndef parse_infra(lines, comps, opts):\n", "    pass\n"),
            edited("\nFATAL = re.compile(", "r'x|' + "), edited("def clean(line):\n", "    pass\n"),
            edited("def apply_parser_config(block):\n", "    pass\n")}) == 6,
        "dropped: a top-level statement, a write by del, by any method, by a nested target in an unreached function,"
        " a decorator on a parser":
            k0 not in {parser_source_key(me.replace("\nDEFAULT_INFRA_KEYS, ", '\nINFRA_KEYS.append((r"reset", "INFRA reset"))\n'
                                                                         "DEFAULT_INFRA_KEYS, ", 1)),
                       *(edited("def load_repo_config(args):\n", f"    {w}\n")
                         for w in ("del INFRA_KEYS[0]", "INFRA_KEYS.reverse()", "INFRA_KEYS[0][0].x = 1")),
                       parser_source_key(me.replace("\ndef clean(line):\n", "\n@functools.cache\ndef clean(line):\n", 1))},
        "dropped: a reached global written in the __main__ guard, by subscript or by name":
            k0 not in {edited('if __name__ == "__main__":\n', f"    {w}\n")
                       for w in ("PARSERS['phpunit'] = PARSERS['infra']", "INFRA_KEYS = []")},
    }
    cases = dict(cases, parse_cache_key=None)
    st.done = len(cases)
    if not all(pk.values()):
        failed.append("parse_cache_key")
        print(f"FAIL parse_cache_key: {[k for k, v in pk.items() if not v]}", file=sys.stderr)
    # parse prefilter: FATAL searched only on lines holding "Fatal error:", INFRA once per distinct line (parse_infra);
    # an INFRA line that parse_phpunit would make a timeout or phpunit-error record is parse_infra's only
    class Counted:
        def __init__(self, rx):
            self.rx, self.n = rx, 0

        def search(self, line):
            self.n += 1
            return self.rx.search(line)
    real_fatal, real_infra = FATAL, INFRA
    body = [f"  {'.' * 40} {k:4d} / 300 Foo\\T{k}Test::test{k % 50}" for k in range(300)] + [
        "PHP Fatal error:  Allowed memory size exhausted", "Fatal error: Uncaught Error in /src/Symfony/A/B.php:3",
        "x.zip is a corrupted zip archive", "Timeout src/Symfony/Component/Process", "There was 1 failure:", "",
        "1) Foo\\BarTest::testBaz", "boom"]
    globals().update(FATAL=Counted(real_fatal), INFRA=Counted(real_infra))
    try:
        got = parse_lines(list(body))[0]
        calls = (FATAL.n, INFRA.n)
    finally:
        globals().update(FATAL=real_fatal, INFRA=real_infra)
    apply_parser_config({"infra": [["Timeout src/", "INFRA timeout"], ["error occurred inside PHPUnit", "INFRA phpunit"]]})
    try:
        owned = sorted((r["kind"], r["key"]) for r in parse_lines(["Timeout src/Symfony/Component/Process", "An error occurred inside PHPUnit."])[0])
    finally:
        apply_parser_config({})
    pf = {
        "FATAL searched on the 2 fatal lines only": calls[0] == 2,
        "INFRA searched once per distinct line, plus the Timeout record candidate": calls[1] == len(set(body)) + 1,
        "records: fatal, test, timeout": sorted(r["kind"] for r in got) == ["fatal", "test", "timeout"],
        "an INFRA Timeout or PHPUnit error line: an infra record only": owned
            == [("infra", "INFRA phpunit"), ("infra", "INFRA timeout")],
    }
    cases = dict(cases, parse_prefilter=None)
    st.done = len(cases)
    if not all(pf.values()):
        failed.append("parse_prefilter")
        print(f"FAIL parse_prefilter: {[k for k, v in pf.items() if not v]}; calls {calls}, kinds {[r['kind'] for r in got]},"
              f" owned {owned}",
              file=sys.stderr)
    # resolve without --full-logs: annotations come from cache/annotations/ on the next run (an error is not cached),
    # unless --refetch; the stored log is grepped in one streamed pass, as grep_lines on the whole text
    def fake_gh_ann(*argv, raw=False):
        path = argv[-1]
        netcalls.append(path)
        jid = int(path.split("/")[-2])
        if path.endswith("/annotations"):
            if jid == 803:
                raise RuntimeError("502 Bad Gateway")
            return json.dumps([{"annotation_level": "failure", "message": "boom"}] if jid == 801 else [])
        return f"setup {jid}\nProcess completed with exit code 1\n"  # nothing the tail grep takes
    rc = {}
    globals()["gh"] = fake_gh_ann
    try:
        with tempfile.TemporaryDirectory() as fx:
            jdump(os.path.join(fx, "scan.json"), {})
            with open(os.path.join(fx, "failures.jsonl"), "w", encoding="utf-8") as f:
                for jid in (801, 802, 803):
                    f.write(json.dumps({"run_id": 80, "job_id": jid, "job": f"j{jid}", "branch": "7.4", "kind": "unattributed",
                                        "key": f"UNATTRIBUTED j{jid}", "excerpt": ""}) + "\n")
            rn = argparse.Namespace(dir=fx, jobs=None, log_urls=None, no_gh=False, full_logs=False, skip_branches=[],
                                    parallel=2, refetch=False)
            runs = []
            for refetch in (False, False, True):
                del netcalls[:]
                cmd_resolve(argparse.Namespace(**{**vars(rn), "refetch": refetch}))
                runs.append((sorted(netcalls), jload(os.path.join(fx, "resolve.json"))))
            rc["first run: one annotation call per job"] = [c for c in runs[0][0] if c.endswith("/annotations")] == [
                f"repos/{REPO}/check-runs/{j}/annotations" for j in (801, 802, 803)]
            rc["second run: only the failed annotation call again, no log call"] = runs[1][0] == [
                f"repos/{REPO}/check-runs/803/annotations"]
            rc["same resolve.json on every run"] = runs[0][1] == runs[1][1] == runs[2][1] and [
                r["source"] for r in runs[0][1]] == ["annotations", "full log", "full log"]
            rc["--refetch asks again"] = len([c for c in runs[2][0] if c.endswith("/annotations")]) == 3
    finally:
        globals()["gh"] = real_gh

    def grep_whole(text, limit=40):  # grep_lines as it was, on the whole text, for the streamed one to match
        lines, out = [clean(x) for x in text.splitlines()], []
        for i, l in enumerate(lines):
            if GREP.search(l):
                for b in [l] + ([lines[i + 1].strip()] if re.match(r"^\s*\d+x", l) and i + 1 < len(lines) else []):
                    b = scrub(b)[:220]
                    if b and b not in out:
                        out.append(b)
        return out[:limit]
    texts = [open(x, encoding="utf-8", errors="replace").read() for x in sorted(glob.glob(os.path.join(here, "selftest*", "*.log")))]
    texts.append("".join(f"  {k}x: deprecated {k % 7}\n    in Foo::test{k}\n" for k in range(60)) + "  3x: last\n")
    rc["grep_stream equals grep_lines on the whole text"] = all(
        grep_stream(iter(t.splitlines()), n) == grep_whole(t, n) for t in texts for n in (3, 40))
    cases = dict(cases, resolve_cache=None)
    st.done = len(cases)
    if not all(rc.values()):
        failed.append("resolve_cache")
        print(f"FAIL resolve_cache: {[k for k, v in rc.items() if not v]}; calls {[r[0] for r in runs]}", file=sys.stderr)
    # incremental parse: a second `all` with no input change parses no log and writes the same files; a changed log
    # is parsed again alone; a parser config change or --full parses every log; log_lines splits as splitlines()
    def snapshot(d):
        return {os.path.relpath(x, d): open(x, "rb").read() for x in sorted(
            glob.glob(os.path.join(d, "*.jsonl")) + glob.glob(os.path.join(d, "out", "*.*"))
            + glob.glob(os.path.join(d, "out", "candidates", "*"))) if not x.endswith("STAMP")}
    inc = {}
    with tempfile.TemporaryDirectory() as fx:
        jdump(os.path.join(fx, "scan.json"), {})
        for jid in (91, 92, 93):
            jdump(os.path.join(fx, "cache", "runs", f"{jid}.json"), {"id": jid, "workflow": "u.yml", "branch": "7.4",
                                                                     "event": "push", "sha": f"s{jid}", "created_at": "2026-11-02"})
            save_job(argparse.Namespace(dir=fx), jid, jid, "Unit", "There was 1 failure:\n\n1) N\\ATest::testA\nIdle timeout reached\n"
                     if jid != 93 else "no test output\nProcess completed with exit code 1.\n", full=True)
        an = argparse.Namespace(dir=fx, repo=None, kb=None, strict=False, full=False)
        cmd_all(an)
        first, n1 = snapshot(fx), an.reparsed
        cmd_all(an)
        inc["second all: no log parsed, same files"] = (an.reparsed, snapshot(fx)) == (0, first) and n1 == 3
        save_job(argparse.Namespace(dir=fx), 92, 92, "Unit", "There was 1 failure:\n\n1) N\\ATest::testA\nIdle timeout reached\n"
                 "\n2) N\\ATest::testB\nboom\n\nmore\n", full=True)
        cmd_parse(an)
        n3, changed = an.reparsed, snapshot(fx)
        fn = argparse.Namespace(**{**vars(an), "full": True})
        cmd_parse(fn)
        inc["a changed log alone is parsed again, as --full gives"] = (n3, fn.reparsed, snapshot(fx)) == (1, 3, changed) \
            and changed != first
        with gzip.open(os.path.join(fx, "cache", "logs", "91.log.gz"), "wt", encoding="utf-8") as f:  # same meta
            f.write("There was 1 failure:\n\n1) N\\ATest::testZ\nIdle timeout reached\n")
        cmd_parse(an)
        inc["a log rewritten under the same meta is parsed again"] = an.reparsed == 1 and any(
            '"N\\\\ATest::testZ"' in l for l in open(os.path.join(fx, "failures.jsonl"), encoding="utf-8"))
        apply_parser_config({"ci_errors": True})
        try:
            cmd_parse(an)
        finally:
            apply_parser_config({})
        inc["a parser config change parses every log"] = an.reparsed == 3
        text = "a\r\nb\rc\x0bd e\x1c\n\n\x1b[31mf\x1b[0m\ng"
        with gzip.open(os.path.join(fx, "cache", "logs", "99.log.gz"), "wt", encoding="utf-8") as f:
            f.write(text)
        inc["log_lines splits as splitlines() and cleans"] = log_lines(argparse.Namespace(dir=fx), 99) == [
            clean(l) for l in read_log(argparse.Namespace(dir=fx), 99).splitlines()] == ["a", "b", "c", "d", "e", "", "", "f", "g"]
    inc["a numbered line seen before its section still counts in it (memoized lines)"] = [r["key"] for r in parse_log(
        "1) A\\BTest::testC\nboom\nThere was 1 failure:\n\n1) A\\BTest::testC\nboom\n")[0]] == ["A\\BTest::testC"]
    inc["a component line seen again still sets it (memoized lines)"] = track_components(
        ["Testing src/A", "x", "Testing src/B", "x", "Testing src/A", "x"]) == ["src/A"] * 2 + ["src/B"] * 2 + ["src/A"] * 2
    cases = dict(cases, incremental_parse=None)
    st.done = len(cases)
    if not all(inc.values()):
        failed.append("incremental_parse")
        print(f"FAIL incremental_parse: {[k for k, v in inc.items() if not v]}", file=sys.stderr)
    # scan: the recipe's order and windows, the missed-runs count, scan.json written as kept; resolve on a new dir
    sc, calls = {}, []
    saved = {n: globals()[n] for n in ("cmd_collect", "cmd_all", "cmd_resolve", "cmd_link", "failed_runs")}
    missed = []
    with tempfile.TemporaryDirectory() as fx:
        layout = ('{\n "events": ["push"],\n "parser": {"real_patterns": [["x", "y"]]},\n "repo": "o/r",\n'
                  ' "since": "2026-09-01",\n "until": "2026-11-20",\n "workflows": ["u.yml"]\n}\n')
        with open(os.path.join(fx, "scan.json"), "w", encoding="utf-8") as f:
            f.write(layout)
        try:
            globals().update(
                cmd_collect=lambda a: calls.append(("collect", a.since, a.until, a.all_runs, a.reruns, a.workflows)),
                cmd_all=lambda a: calls.append(("all", a.repo)),
                cmd_resolve=lambda a: calls.append(("resolve", a.full_logs, a.jobs, a.parallel)),
                cmd_link=lambda a: calls.append(("link", a.quick)),
                failed_runs=lambda a, wf, ev, window: calls.append(("list", wf, ev, window)) or [{"id": r} for r in missed])
            sn = argparse.Namespace(dir=fx, until="2026-11-27", since=None, overlap=14, repo="/clone", kb=None, jobs=3,
                                    skip_branches=[], extract=False, archive_month=None, archive_dir=None)
            cmd_scan(sn)
            sc["recipe in order, windows from the previous until"] = calls == [
                ("list", "u.yml", "push", "2026-11-06..2026-11-19"),
                ("collect", "2026-11-20", "2026-11-27", False, False, ["u.yml"]),
                ("collect", "2026-11-06", "2026-11-27", True, False, ["u.yml"]),
                ("collect", "2026-11-06", "2026-11-27", False, True, ["u.yml"]),
                ("all", "/clone"), ("resolve", True, None, 3), ("all", "/clone"), ("link", True), ("all", "/clone")]
            with open(os.path.join(fx, "scan.json"), encoding="utf-8") as f:
                sc["scan.json: only until and scanned_at change, layout kept"] = re.sub(
                    r',\n "scanned_at": "\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ"', "", f.read()) == layout.replace("2026-11-20", "2026-11-27")
            sc["scanned_at: kept, a day behind until kept, older dropped"] = [
                scanned_at({"until": u, "scanned_at": "2026-11-20T23:58:00Z"}) for u in ("2026-11-20", "2026-11-21", "2026-11-22")
            ] == ["2026-11-20T23:58:00Z"] * 2 + [""]
            del calls[:]
            missed[:] = [5]
            cmd_scan(argparse.Namespace(**{**vars(sn), "until": "2026-11-30"}))
            sc["a missed failed run: failed runs collected from the overlap start"] = calls[1][:3] == (
                "collect", "2026-11-13", "2026-11-30")
            del calls[:]
            subprocess.run(["git", "init", "-q", os.path.join(fx, "repo")], check=True)
            try:
                cmd_scan(argparse.Namespace(**{**vars(sn), "until": "2026-11-30", "archive_month": "2026-11",
                                               "archive_dir": os.path.join(fx, "repo", "logs")}))
            except SystemExit:
                pass
            sc["an archive dir in a git work tree stops the scan before collect"] = calls == []
            with tempfile.TemporaryDirectory() as arch_dir:
                bad = os.path.join(arch_dir, f"{os.path.basename(fx)}-logs-2026-11.tar.xz")
                with open(bad, "wb") as f:
                    f.write(b"not an archive")
                stop = None
                try:
                    cmd_scan(argparse.Namespace(**{**vars(sn), "until": "2026-11-30", "archive_month": "2026-11",
                                                   "archive_dir": arch_dir}))
                except SystemExit as e:
                    stop = e
                except Exception as e:  # a traceback is what this case guards against
                    stop = e
                sc["a damaged month archive stops the scan before collect, with a message"] = (
                    calls == [] and isinstance(stop, SystemExit) and "damaged" in str(stop)
                    and open(bad, "rb").read() == b"not an archive")
        finally:
            globals().update(saved)
    with tempfile.TemporaryDirectory() as fx:
        with open(os.path.join(fx, "scan.json"), "w", encoding="utf-8") as f:
            f.write("{}\n")
        set_scan_value(os.path.join(fx, "scan.json"), "until", "2026-12-01")
        sc["a missing key is added"] = jload(os.path.join(fx, "scan.json")) == {"until": "2026-12-01"}
        for body in ('{"repo": "o/r", "until": "2026-11-20"}\n', '{\n "until": null\n}\n'):
            with open(os.path.join(fx, "scan.json"), "w", encoding="utf-8") as f:
                f.write(body)
            try:
                set_scan_value(os.path.join(fx, "scan.json"), "until", "2026-11-27")
            except SystemExit:
                pass
            with open(os.path.join(fx, "scan.json"), encoding="utf-8") as f:
                sc[f"a key the text edit cannot reach is refused, not added twice: {body[:12]!r}"] = f.read() == body
        cmd_resolve(argparse.Namespace(dir=fx, log_urls=None, jobs=None, no_gh=True, refetch=False, parallel=1,
                                       full_logs=True, skip_branches=[]))
        sc["resolve on a new state dir (no failures.jsonl)"] = jload(os.path.join(fx, "resolve.json")) == []
    # scan-report: totals against a commit, each with its second count; fetch errors after the last scan marker
    rep = {}
    with tempfile.TemporaryDirectory() as gitroot:
        fx = os.path.join(gitroot, "st")
        os.makedirs(fx)
        git = lambda *a: subprocess.run(["git", "-C", gitroot, "-c", "user.name=t", "-c", "user.email=t@t", *a],
                                        capture_output=True, check=True)

        def row(rid, concl="failure", day="05", attempt=1):
            return {"run_id": rid, "workflow": "u.yml", "event": "push", "branch": "7.4", "sha": f"s{rid}",
                    "created_at": f"2026-11-{day}T00:00:00Z", "conclusion": concl, "run_attempt": attempt}

        def write(runs, recs):
            with open(os.path.join(fx, "allruns.jsonl"), "w", encoding="utf-8") as f:
                f.writelines(json.dumps(r, sort_keys=True) + "\n" for r in runs)
            with open(os.path.join(fx, "failures.jsonl"), "w", encoding="utf-8") as f:
                f.writelines(json.dumps(r) + "\n" for r in recs)
            cmd_parse(argparse.Namespace(dir=fx, repo=None))
        jdump(os.path.join(fx, "scan.json"), {"until": "2026-11-30"})
        write([row(1), row(2, "success")], [rec(11, "A::t", "boom")])
        git("init", "-q")
        git("add", "-A")
        git("commit", "-qm", "base")
        write([row(1), row(2, "success"), row(3, day="06"), row(4, "success", "06", 2)],
              [rec(11, "A::t", "boom"), rec(31, "B::t", "Idle timeout reached"), rec(41, "B::t", "Idle timeout reached")])
        os.makedirs(os.path.join(fx, "cache"))
        with open(os.path.join(fx, "cache", "collect-progress.log"), "w", encoding="utf-8") as f:
            f.write("10:00:00 error job 9: old\n10:00:01 scan start 2026-11-30..2026-12-01, overlap from 2026-11-16\n"
                    "10:00:02 error job 7: gh api failed: HTTP 410: Gone\n10:00:03 2026-11-06 u.yml 7.4 run 3: 0 logs, 1 errors\n")
        jdump(os.path.join(fx, "resolve.json"), [{"job_id": 8, "fetch": "gh api failed: HTTP 410", "source": "none"},
                                                 {"job_id": 10, "fetch": "gh api failed: HTTP 410", "source": "annotations"},
                                                 {"job_id": 9, "fetch": "gh api ok", "source": "full log"}])
        save_job(argparse.Namespace(dir=fx), 1, 9, "Unit", "full\n", full=True)
        import contextlib
        import io as io_
        buf = io_.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io_.StringIO()):
            cmd_scan_report(argparse.Namespace(dir=fx, base="HEAD", since=None, no_gh=True))
        text = buf.getvalue()
        rep["allruns.jsonl rows, with a duplicate-id check that says what it is"] = (
            "`allruns.jsonl`: 2 -> 4 rows, added 2, lost 0, changed 0. Duplicate-id check, not an independent count (with "
            "unique run ids it always agrees), lines only one side has: +2 -0 (agree)" in text)
        rep["records added, with the record-level second count"] = (
            "Failure records: 1 -> 3, added 2, lost 0. Second method, the state dir's own failures.jsonl and runs.jsonl "
            "lines (at HEAD, on disk), joined by hand: 1 -> 3, added 2, lost 0 (agree)" in text)
        rep["backlog entries added, each count checked against BACKLOG.md"] = (
            "Backlog: 1 -> 2, added 1 {'flaky': 1}" in text and "BACKLOG.md is rendered from backlog.json): 1 -> 2, added 1 "
            "{'flaky': 1}, reclassified 0, status changed 0, lost 0 (agree)" in text)
        rep["candidate files, checked against the files candidates.json names"] = (
            "(candidates writes both): the files candidates.json names: " in text)
        rep["collect fetch errors after the last scan marker only, by status, with the jobs still missing"] = (
            "Collect fetch errors since the last `scan` marker: 1 (410: 1); 1 job named there still has no cached log "
            "(no independent second count: the per-run `N errors` come from the same counter)." in text)
        rep["resolve fetch errors, second count the jobs with no full log in cache/ (annotations too)"] = (
            "Resolve fetch errors (resolve.json): 2. Second method, its jobs with no full log in cache/: 2 (agree)."
            in text)
        rep["monthly rates from allruns.jsonl"] = "| 2026-11 | 4 | 1 (25.0 %) | 2 (50.0 %) |" in text
        rep["nothing disagrees"] = "DISAGREE" not in text
        rep["failed runs by day skipped by --no-gh"] = (
            "## Failed runs by day: runs API against runs.jsonl\n- not counted (--no-gh)." in text)
        # a run's sha changes: its records are replaced, which a net count (3 -> 3) cannot see
        git("add", "-A")
        git("commit", "-qm", "scan")
        with open(os.path.join(fx, "runs.jsonl"), encoding="utf-8") as f:
            rows = [json.loads(l) for l in f if l.strip()]
        with open(os.path.join(fx, "runs.jsonl"), "w", encoding="utf-8") as f:
            f.writelines(json.dumps(dict(r, sha="other") if r["run_id"] == 3 else r) + "\n" for r in rows)
        buf = io_.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io_.StringIO()):
            cmd_scan_report(argparse.Namespace(dir=fx, base="HEAD", since=None, no_gh=True))
        text = buf.getvalue()
        rep["a replaced record is counted on both sides, not netted"] = (
            "Failure records: 3 -> 3, added 1, lost 1. Second method, the state dir's own failures.jsonl and runs.jsonl "
            "lines (at HEAD, on disk), joined by hand: 3 -> 3, added 1, lost 1 (agree)" in text)
        rep["backlog and candidates say their second count shares its source"] = (
            "Consistency check, same source (BACKLOG.md is rendered from backlog.json): " in text
            and "Consistency check, same source (candidates writes both): " in text)
        # a rebuild that loses a record: only a second count read from the state dir's own files sees it
        real_parse, parses = cmd_parse, []

        def lossy_parse(a):  # the second rebuild is the state dir now
            real_parse(a)
            parses.append(a.dir)
            if len(parses) != 2:
                return
            path = os.path.join(a.dir, "failures.jsonl")
            with open(path, encoding="utf-8") as f:
                lines = f.readlines()
            lines.remove(next(l for l in lines if '"jobs"' in l))
            with open(path, "w", encoding="utf-8") as f:
                f.writelines(lines)
        buf = io_.StringIO()
        try:
            globals()["cmd_parse"] = lossy_parse
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io_.StringIO()):
                cmd_scan_report(argparse.Namespace(dir=fx, base="HEAD", since=None, no_gh=True))
        finally:
            globals()["cmd_parse"] = real_parse
        rep["a record lost by the rebuild is a DISAGREE"] = any(
            l.startswith("- Failure records:") and "DISAGREE" in l for l in buf.getvalue().splitlines())
    weeks = []
    try:
        globals()["gh"] = lambda *a, **k: weeks.append(next(x for x in a if x.startswith("created="))) or "2026-11\n2026-12"
        got = extra_workflow_reruns(None, {"report_workflows": ["f.yml"], "events": ["push"]}, "2026-11-25", "2026-12-08")
    finally:
        globals()["gh"] = real_gh
    rep["report_workflows: weekly listings summed by month"] = (got, weeks) == (
        {"f.yml": {"2026-11": 2, "2026-12": 2}}, ["created=2026-11-25..2026-12-01", "created=2026-12-02..2026-12-08"])
    # failed runs by day: the runs API listing (a week and an event a call), then each day against runs.jsonl
    calls = []
    lines = {("created=2026-11-01..2026-11-07", "event=pull_request"): "5\t2026-11-03T10:00:00Z\tpull_request\tfeat\tfork\n",
             ("created=2026-11-01..2026-11-07", "event=push"): "6\t2026-11-03T11:00:00Z\tpush\t5.4\t\n"}
    try:
        globals()["gh"] = lambda *a, **k: calls.append(a) or lines.get(
            (next(x for x in a if x.startswith("created=")), next(x for x in a if x.startswith("event="))), "")
        got = api_failed_runs({"workflows": ["u.yml"], "events": ["push", "pull_request"]}, "2026-11-01", "2026-11-09")
    finally:
        globals()["gh"] = real_gh
    rep["failed runs: a week and an event a call, branch labelled as run_branch"] = (
        len(calls) == 4 and all("status=failure" in a for a in calls)
        and got == {5: {"date": "2026-11-03", "created_at": "2026-11-03T10:00:00Z", "event": "pull_request",
                        "base": None, "branch": "fork:feat"},
                    6: {"date": "2026-11-03", "created_at": "2026-11-03T11:00:00Z", "event": "push", "base": None,
                        "branch": "5.4"}})
    pr = lambda rid: {"date": "2026-11-03", "created_at": "", "event": "pull_request", "base": None, "branch": f"f:b{rid}"}
    api_ = {1: pr(1), 2: pr(2), 3: pr(3), 4: dict(pr(4), event="push")}
    real_bases = add_bases
    try:
        globals()["add_bases"] = lambda a, runs: [r.update(base="5.4") for r in runs] and runs
        looked = api_bases(None, api_, {1: {}}, {2: {"base": "main"}})
    finally:
        globals()["add_bases"] = real_bases
    rep["failed runs: bases looked up as collect does, only for PR runs neither file explains"] = (
        [r["branch"] for r in looked] == ["f:b3"] and api_[3]["base"] == "5.4" and api_[1]["base"] is None)
    day = lambda d, b="7.4": {"date": f"2026-11-0{d}", "event": "push", "branch": b, "base": None}
    led = lambda d, wf="u.yml": {"conclusion": "failure", "workflow": wf, "event": "push", "date": f"2026-11-0{d}"}
    sc = {"workflows": ["u.yml"], "events": ["push"], "out_of_scope_branches": ["5.4"]}
    api_, ledger_ = {1: day(3), 2: day(3, "5.4"), 3: day(4), 4: day(4)}, {1: led(3), 7: led(5), 8: led(5, "other.yml")}
    listed_ = {3: {"conclusion": "failure", "created_at": "2026-11-08T00:00:00Z"}}
    got = failed_runs_by_day(api_, ledger_, listed_, sc, "2026-11-01", "2026-11-09")
    rep["failed runs by day: each difference named, a collect gap is a DISAGREE"] = got == [
        "- 2026-11-01..2026-11-09, scan.json workflows and events: runs API 4 failed runs, runs.jsonl 2 rows of "
        "conclusion failure; 0 days agree, 3 differ (DISAGREE: 2 runs not explained, investigate before writing it "
        "down). Second method: the runs API queried now; expected differences are a branch in out_of_scope_branches, "
        "a run re-run green since `collect` and a run created after the last one allruns.jsonl lists.",
        "| day | runs API | runs.jsonl | differences |", "|---|---|---|---|",
        "| 2026-11-03 | 2 | 1 | API only, out_of_scope_branches: 1 (2) |",
        "| 2026-11-04 | 2 | 0 | API only, in allruns.jsonl (failure), no runs.jsonl row: 1 (3); API only, not in "
        "allruns.jsonl: 1 (4) |",
        "| 2026-11-05 | 0 | 1 | runs.jsonl only, not failed in the runs API now: 1 (7) |"]
    late = dict(day(9), created_at="2026-11-09T18:00:00Z")
    got = failed_runs_by_day({1: day(3), 2: day(3, "5.4"), 9: late}, {1: led(3)}, listed_, sc, "2026-11-01", "2026-11-09")
    rep["failed runs by day: expected differences only (out of scope, created after the listing) agree"] = (
        "(agree: every difference is expected)" in got[0]
        and "API only, created after the last run allruns.jsonl lists: 1 (9)" in got[-1])
    cases = dict(cases, scan_report=None)
    st.done = len(cases)
    if not all(rep.values()):
        failed.append("scan_report")
        print(f"FAIL scan_report: {[k for k, v in rep.items() if not v]}\n{text}", file=sys.stderr)
    # extract: Collision listing, failure block, summary, the lines before ##[error]; a committable file per job
    ts = "2026-11-02T10:00:{:02d}.0000000Z "
    log = [ts.format(i % 60) + l for i, l in enumerate(
        ["##[group]Run php artisan test", "setup noise"] + [f"noise {k}" for k in range(40)] +
        ["   PASS  Tests\\Unit\\OkTest", "  ✓ it works", "", "   FAIL  Tests\\Unit\\BadTest", "  ✓ first",
         "  \x1b[31m⨯\x1b[39m it breaks                0.10s", "  ✓ last", "", "  ──────", "   FAILED  Tests\\Unit\\BadTest > it breaks",
         "  Failed asserting that false is true. See https://example.test/x?sig=secret", "", "  at tests/Unit/BadTest.php:12"] +
        [f"filler {k}" for k in range(30)] +
        ["  Tests:    1 failed, 2 passed (3 assertions)", "  Duration: 1.00s", "##[error]Process completed with exit code 1."])]
    ext = extract_text(log, "# job 5")
    xl = ext.splitlines()
    xt = {
        "header with the line count and the version": xl[0] == f"# job 5 ({len(log)} lines; extract v{EXTRACT_VERSION})",
        "step header kept, its noise not": xl[1].startswith("1: ") and "Run php artisan test" in xl[1] and xl[2] == "...",
        "failed test with 3 lines before, 1 after, timestamps kept": any(
            l.startswith(f"{46}: 2026-11-02T10:00:45") and l.endswith("FAIL  Tests\\Unit\\BadTest") for l in xl)
            and any(l.startswith("47: ") for l in xl) and any(l.startswith("49: ") for l in xl)
            and not any(l.startswith("43: ") for l in xl),
        "colours stripped": not any("\x1b" in l for l in xl),
        "failure block until the next header, URL cut to its host": any(
            "Failed asserting that false is true. See example.test" in l for l in xl) and "secret" not in ext,
        "summary kept": any("Tests:    1 failed" in l for l in xl) and any("Duration: 1.00s" in l for l in xl),
        "the 25 lines before ##[error] and 2 after": [l.split(":")[0] for l in extract_text(
            [f"n{k}" for k in range(40)] + ["##[error]boom", "a", "b", "c"], "#").splitlines()[1:]]
            == ["..."] + [str(k) for k in range(16, 44)],
        "a far class header is kept with its failed test": "1: " + "   FAIL  Tests\\Unit\\FarTest" in extract_text(
            ["   FAIL  Tests\\Unit\\FarTest"] + ["  ✓ ok"] * 10 + ["  ⨯ breaks"], "#"),
        "PHPUnit numbered failure is a block": extract_text(["1) A\\BTest::testC", "boom", "x"], "#").splitlines()[1:]
            == ["1: 1) A\\BTest::testC", "2: boom", "3: x"],
    }
    with tempfile.TemporaryDirectory() as fx:
        en = argparse.Namespace(dir=fx, refresh=False)
        save_job(en, 7, 70, "Unit", "\n".join(log) + "\n", full=True)
        cmd_extract(en)
        path = os.path.join(fx, EXTRACT_DIR, "70.txt")
        first = open(path, encoding="utf-8").read()
        xt["one file per job in <dir>/extracts/"] = first == extract_text(log, "# job 70 run 7 Unit")
        with open(path, "w", encoding="utf-8") as f:
            f.write(first.replace(f"extract v{EXTRACT_VERSION})", "extract v0)", 1))
        cmd_extract(en)
        xt["a file of an older version is rewritten"] = open(path, encoding="utf-8").read() == first
        with open(path, "a", encoding="utf-8") as f:
            f.write("kept\n")
        os.utime(log_file(en, 70), (0, 0))  # times set by hand: two writes within one clock step get the same one
        cmd_extract(en)
        xt["a current file is kept without --refresh"] = open(path, encoding="utf-8").read().endswith("kept\n")
        save_job(en, 7, 70, "Unit", "\n".join(log + ["one more line"]) + "\n", full=True)
        os.utime(log_file(en, 70), (1, 1))
        os.utime(path, (1, 1))  # replaced within the clock step of the extract
        cmd_extract(en)
        xt["a file whose log was replaced is rewritten"] = open(path, encoding="utf-8").read() == extract_text(
            log + ["one more line"], "# job 70 run 7 Unit")
        same_len = log + ["one other line"]
        os.unlink(p(en, "cache", "jobs", "70.json"))
        save_job(en, 7, 70, "Unit", "\n".join(same_len) + "\n", full=True)
        os.utime(path, (0, 0))  # the extract predates the replaced log
        cmd_extract(en)
        xt["a log replaced with the same line count rewrites its extract"] = (
            open(path, encoding="utf-8").read() == extract_text(same_len, "# job 70 run 7 Unit"))
        os.utime(log_file(en, 70), (0, 0))
        reads, real_raw = [], raw_log_lines
        try:
            globals()["raw_log_lines"] = lambda a, j: reads.append(j) or real_raw(a, j)
            cmd_extract(en)
        finally:
            globals()["raw_log_lines"] = real_raw
        xt["an extract newer than its log is kept without reading the log"] = reads == []
        # archive: the logs of one month, outside any git work tree, same bytes twice
        save_job(en, 8, 80, "Unit", "december log\n", full=True)
        with open(os.path.join(fx, "runs.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"run_id": 7, "date": "2026-11-02"}) + "\n" + json.dumps({"run_id": 8, "date": "2026-12-01"}) + "\n")
        with tempfile.TemporaryDirectory() as out:
            import tarfile
            a1 = open(archive_logs(en, "2026-11", out), "rb").read()
            a2 = open(archive_logs(en, "2026-11", out), "rb").read()
            with tarfile.open(os.path.join(out, f"{os.path.basename(fx)}-logs-2026-11.tar.xz")) as tar:
                names = tar.getnames()
                body = tar.extractfile("logs/70.log").read().decode()
            xt["archive: that month's logs and metas, decompressed, same bytes twice"] = (
                names == ["jobs/70.json", "logs/70.log"] and body == read_log(en, 70) and a1 == a2)
            # a pruned cache must not shrink the month's archive: union, the cached copy wins
            save_job(en, 7, 71, "Unit", "second log\n", full=True)
            archive_logs(en, "2026-11", out)
            os.unlink(log_file(en, 70))
            save_job(en, 7, 71, "Unit", "second log\nfetched again\n", full=True)
            arch = archive_logs(en, "2026-11", out)
            merged = open(arch, "rb").read()
            with tarfile.open(arch) as tar:
                names = {n: tar.extractfile(n).read().decode() for n in tar.getnames()}
            xt["archive: a member no longer cached is kept, the cached copy wins"] = (
                list(names) == ["jobs/70.json", "logs/70.log", "jobs/71.json", "logs/71.log"]
                and names["logs/70.log"] == body and names["logs/71.log"] == "second log\nfetched again\n")
            os.unlink(p(en, "cache", "jobs", "70.json"))
            save_job(en, 7, 70, "Unit", "\n".join(same_len) + "\n", full=True)
            with tempfile.TemporaryDirectory() as out2:
                xt["archive: a merge gives the bytes of one write from a full cache"] = (
                    open(archive_logs(en, "2026-11", out2), "rb").read() == merged)
            os.unlink(log_file(en, 70))
            os.unlink(log_file(en, 71))
            xt["archive: nothing cached for the month leaves the archive as it is"] = (
                archive_logs(en, "2026-11", out) is None and open(arch, "rb").read() == merged)
        with tempfile.TemporaryDirectory() as other, tempfile.TemporaryDirectory() as outside:
            subprocess.run(["git", "init", "-q", other], check=True)
            os.symlink(other, os.path.join(outside, "link"))
            refused = []
            for dest in (os.path.join(other, "new", "dir"), os.path.join(outside, "link", "x")):
                try:
                    archive_dest("2026-11", dest)
                except SystemExit:
                    refused.append(dest)
            xt["archive: refused in any git work tree, through a symlink too"] = len(refused) == 2
            try:
                archive_dest("2026-13", outside)
                xt["archive: a month that is not YYYY-MM is refused"] = False
            except SystemExit:
                xt["archive: a month that is not YYYY-MM is refused"] = True
    cases = dict(cases, extract_archive=None)
    st.done = len(cases)
    if not all(xt.values()):
        failed.append("extract_archive")
        print(f"FAIL extract_archive: {[k for k, v in xt.items() if not v]}\n{ext}", file=sys.stderr)
    cases = dict(cases, scan_command=None)
    st.done = len(cases)
    if not all(sc.values()):
        failed.append("scan_command")
        print(f"FAIL scan_command: {[k for k, v in sc.items() if not v]}; calls {calls}", file=sys.stderr)
    groups_ = dict(selftest_suggested(), notice_kind=selftest_notice(), allruns_listing=selftest_listing(),
                   subject_kind=selftest_subject_kind(), sig_path=selftest_sig_path(),
                   flaky_patterns=selftest_flaky_patterns(), failed_command=selftest_failed_command(),
                   clear_fix=selftest_clear_fix(), board_groups=selftest_board_groups(), progress=selftest_progress(), pages=selftest_pages(),
                   broken_runs=selftest_broken_runs(), claim=selftest_claim(), close=selftest_close(), gitlab=selftest_gitlab(), pr_status=selftest_pr_status(), method_paths=selftest_method_paths())
    for name, checks in groups_.items():
        cases = dict(cases, **{name: None})
        if not all(checks.values()):
            failed.append(name)
            print(f"FAIL {name}: {[k for k, v in checks.items() if not v]}", file=sys.stderr)
    print(f"selftest: {len(cases) - len(failed)}/{len(cases)} passed" + (" (expected files rewritten)" if args.update else ""),
          file=sys.stderr)
    if failed:
        raise SystemExit(1)


def selftest_pr_status():
    """board/pr_status.py finds the pull request of a fix branch, and never another contributor's: {check: passed}."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("pr_status", os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "board", "pr_status.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)

    def pull(n, owner, ref, repo="r-fork"):
        return {"number": n, "html_url": f"u/{n}", "user": {"login": owner},
                "head": {"ref": ref, "repo": {"full_name": f"{owner}/{repo}"} if repo else None}}

    def find(api, search=(), shas=None, fork="Me/r-fork"):
        def gh(path, *a):
            asked.append((path, a))
            return ({"items": list(search)}, None) if path == "search/issues" else (None, "HTTP 403") if api is None else (api, None)
        m.gh = gh
        m.heads = lambda repo, *refs: None if shas is None else {
            r: s for r, s in shas.items() if r in refs or refs == ("refs/heads/*",) and r.startswith("refs/heads/")}
        return m.find_pr("o/r", "fix-a", fork)
    ours, longer, other = pull(1, "Me", "fix-a"), pull(2, "Me", "fix-a-b"), pull(3, "you", "fix-a")
    tip = {"refs/heads/fix-a": "s1", "refs/pull/1/head": "s1", "refs/pull/2/head": "s2", "refs/pull/3/head": "s3"}
    got, asked = {}, []
    find([ours])
    path, params = asked[0]

    class Host:
        def graphql(self, query, **kw):
            return {"project": {"mergeRequests": {"nodes": [dict(
                iid=n, webUrl=f"https://h.x/o/r/-/merge_requests/{n}", state="opened", draft=False, diffHeadSha="s", updatedAt="2026-01-01",
                userNotesCount=0, headPipeline=None, sourceProject={"fullPath": src}) for n, src in ((5, "you/r"), (4, "issue/r-1"))]}}}
    m.gitlab = lambda host: Host()
    rec = {"id": "x", "host": "h.x", "repo": "o/r", "fix_branch": "fix-a"}
    got["gitlab"], got["gitlab, no fork"] = m.gitlab_record({**rec, "fork_repo": "issue/r-1"}), m.gitlab_record(rec)
    return {
        "api: our branch": find([ours]) == ("u/1", None),
        "api: asked by owner and branch, closed ones too": path == "repos/o/r/pulls" and {"head=me:fix-a", "state=all"} <= set(params),
        "api: a longer branch name is not ours": find([longer]) == ("", None),
        "api: the newest of several": find([ours, pull(7, "Me", "fix-a"), longer]) == ("u/7", None),
        "api: a deleted fork is still ours": find([pull(1, "Me", "fix-a", None)]) == ("u/1", None),
        "api: the same branch in another fork of ours": find([pull(1, "Me", "fix-a", "r2")]) == ("", None),
        "no api: confirmed by the commit, wherever the search puts it": find(None, [other, longer, ours], tip) == ("u/1", None),
        "no api: another's branch of the same name is none": find(None, [other], tip) == ("", None),
        "no api: one of ours that is not confirmed is unknown": find(None, [longer], tip)[0] is None,
        "no api: the pull request of another branch of ours is none": find(None, [longer], {**tip, "refs/heads/fix-a-b": "s2"}) == ("", None),
        "no api: git refused is unknown": find(None, [ours])[0] is None,
        "no fork_repo is unknown": find([ours], fork="") == (None, "no fork_repo given"),
        "gitlab: the merge request of our project": got["gitlab"].get("new_pr_url", "").endswith("/4"),
        "gitlab: no fork_repo is unknown": got["gitlab, no fork"]["state"] == "unknown"}


def selftest_listing():
    """parse completes run fields from allruns.jsonl (a bare PR branch, a `?` row), in runs.jsonl and the records, and
    the classify warning names the cause of each pair left without allruns.jsonl data: {check: passed}."""
    import contextlib
    import io
    c = {}
    pr = {"event": "pull_request", "workflow": "u.yml"}
    c["unit: a bare PR branch takes the listing's owner label"] = with_listing(
        dict(pr, branch="fix"), dict(pr, branch="a:fix"))["branch"] == "a:fix"
    c["unit: an owner label is kept against a bare listing"] = with_listing(
        dict(pr, branch="a:fix"), dict(pr, branch="fix"))["branch"] == "a:fix"
    c["unit: another branch's label is not taken"] = with_listing(
        dict(pr, branch="fix"), dict(pr, branch="a:fix2"))["branch"] == "fix"
    c["unit: a push branch is not relabelled"] = with_listing(
        {"event": "push", "branch": "fix"}, {"event": "push", "branch": "a:fix"})["branch"] == "fix"
    c["unit: no listing, no change"] = with_listing(dict(pr, branch="fix"), None) == dict(pr, branch="fix")
    log = ("There was 1 failure:\n\n1) A\\BTest::testX\nFailed asserting that false is true.\n\n"
           "/src/tests/BTest.php:12\n\nFAILURES!\nTests: 1, Assertions: 1, Failures: 1.\n")
    unknown = {"branch": "?", "workflow": "?", "event": "?", "sha": "?", "date": ""}
    ledger = [  # run id, runs.jsonl fields (as an older collect stored them), allruns.jsonl row or None
        (1, dict(pr, branch="fix", sha="s1", date="2026-11-01"), dict(pr, branch="a:fix", base="main")),
        (2, unknown, dict(pr, branch="b:feat")),
        (3, {"event": "push", "workflow": "u.yml", "branch": "main", "sha": "s3", "date": "2026-11-03"},
         {"event": "push", "workflow": "u.yml", "branch": "main"}),
        (4, {"event": "push", "workflow": "u.yml", "branch": "5.4", "sha": "s4", "date": "2026-11-04"}, None),
        (5, dict(pr, branch="c:plain", sha="s5", date="2026-11-05"), dict(pr, branch="plain")),
        (6, {"event": "push", "workflow": "u.yml", "branch": "dev", "sha": "s6", "date": "2026-10-20"}, None),
    ]
    with tempfile.TemporaryDirectory() as sd:
        ns = argparse.Namespace(dir=sd, repo=None, full=False)
        jdump(os.path.join(sd, "scan.json"), {"out_of_scope_branches": ["5.4"]})
        jdump(os.path.join(sd, "manual.json"), {})
        with open(os.path.join(sd, "runs.jsonl"), "w", encoding="utf-8") as f, \
                open(os.path.join(sd, "allruns.jsonl"), "w", encoding="utf-8") as fa:
            for rid, fields, listed in ledger:
                f.write(json.dumps(dict(fields, run_id=rid, conclusion="failure", failed_job_ids=[rid * 10],
                                        parsed_job_ids=[rid * 10])) + "\n")
                if listed:
                    fa.write(json.dumps(dict(listed, run_id=rid, sha=f"s{rid}", conclusion="failure", run_attempt=1,
                                             created_at=f"2026-11-0{rid}T10:00:00Z")) + "\n")
        write_failures(ns, [dict(fields, run_id=rid, job_id=rid * 10, job="Unit", key="A\\BTest::testX", kind="test",
                                 section="failure", excerpt="Failed asserting that false is true.", component=None,
                                 sig=sig_of("test", "Failed asserting that false is true."))
                            for rid, fields, _ in ledger])
        cached_run = {"id": 1, "branch": "fix", "event": "pull_request", "workflow": "u.yml",
                      "created_at": "2026-11-01T10:00:00Z"}
        jdump(os.path.join(sd, "cache", "runs", "1.json"), cached_run)
        save_job(ns, 1, 11, "Unit", log, full=True)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            cmd_classify(ns)
            before = err.getvalue()
            cmd_parse(ns)
            first = open(os.path.join(sd, "runs.jsonl"), encoding="utf-8").read()
            cmd_parse(ns)
            again = open(os.path.join(sd, "runs.jsonl"), encoding="utf-8").read()
            err.truncate(0)
            err.seek(0)
            cmd_classify(ns)
            after = err.getvalue()
        rows = load_ledger(ns)
        c["runs.jsonl: the bare PR branch gets the owner label and the listing's base"] = (
            rows[1]["branch"], rows[1].get("base")) == ("a:fix", "main")
        c["runs.jsonl: a ? row takes every field of the listing"] = {k: rows[2][k] for k in unknown} == {
            "branch": "b:feat", "workflow": "u.yml", "event": "pull_request", "sha": "s2", "date": "2026-11-02"}
        c["runs.jsonl: push rows and an owner label unchanged"] = (
            rows[3]["branch"], rows[5]["branch"], rows[6]["branch"]) == ("main", "c:plain", "dev")
        recs = load_failures(ns)
        c["records: the cached job and the stored one of the run both relabelled"] = sorted(
            (r["job_id"], r["branch"]) for r in recs if r["run_id"] == 1) == [(10, "a:fix"), (11, "a:fix")]
        c["cache/runs/ file left as stored"] = jload(os.path.join(sd, "cache", "runs", "1.json")) == cached_run
        c["a second parse writes the same runs.jsonl"] = first == again
        c["warning before: 5 pairs, the bare label and the ? row among them"] = (
            "no allruns.jsonl data for 5 workflow/branch pairs" in before)
        c["warning after: unlisted runs with their window, out-of-scope apart"] = after.strip().endswith(
            "no allruns.jsonl data for 3 workflow/branch pairs: series detection off there: 2 with runs "
            "allruns.jsonl does not list (run `collect --all-runs --since 2026-10-20 --until 2026-11-05`); "
            "1 on out_of_scope_branches only, which collect --all-runs skips")
    return c


def selftest_notice():
    """Cases of kind `notice` (a PHPUnit or PHP notice section): parse, the read of a stored record, classify,
    candidates and suggestions, on a synthetic state dir: {check: passed}."""
    import contextlib
    import io
    c = {}
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "selftest", "phpunit-notice.log"),
              encoding="utf-8") as f:
        parsed = parse_log(f.read())[0]
    by_section = {}
    for r in parsed:
        by_section.setdefault(r["section"], set()).add(r["kind"])
    c["parse: a PHPUnit notice and a PHP notice give kind notice"] = by_section.get("notice") == {"notice"}
    c["parse: a warning and a risky test stay kind test"] = (by_section.get("risky") == {"test"}
                                                            and "test" in by_section.get("warning", set()))
    c["parse: a PHP warning list after a notice section is not a notice"] = all(
        r["section"] == "warning" for r in parsed if r["key"].endswith("src/Report.php:55"))
    covers = "#[Covers*] and #[Uses*] attributes do not have an effect when the #[CoversNothing] attribute is used"
    c["parse: a #[Covers*] warning and a handler left by a risky test give kind notice"] = {
        r["key"]: r["kind"] for r in parse_log(
            f"1 test triggered 1 PHPUnit warning:\n\n1) N\\CTest::testA\n{covers}\n\nThere were 3 risky tests:\n\n"
            "1) N\\CTest::testB\nTest code or tested code did not remove its own error handlers\n\n"
            "2) N\\CTest::testC\nTest code or tested code did not remove its own exception handlers\n\n"
            "3) N\\CTest::testD\nThis test was aborted after 300 seconds\n")[0]} == {
        "N\\CTest::testA": "notice", "N\\CTest::testB": "notice", "N\\CTest::testC": "notice", "N\\CTest::testD": "test"}
    c["kind: the same words in a failure section stay kind test"] = test_kind("failure", covers) == "test"
    note = "No expectations were configured for the mock object for App\\Clock."
    eq = "Failed asserting that 3 matches expected 4."

    def rec(rid, key, section, kind, excerpt, branch="o:feat"):
        return {"run_id": rid, "job_id": rid * 10, "job": "Unit", "branch": branch, "workflow": "u.yml",
                "event": "pull_request", "sha": f"s{rid}", "date": f"2026-11-0{rid}", "key": key, "kind": kind,
                "section": section, "excerpt": excerpt, "component": "src/X"}
    with tempfile.TemporaryDirectory() as sd, contextlib.redirect_stderr(io.StringIO()):
        ns = argparse.Namespace(dir=sd, repo=None)
        jdump(os.path.join(sd, "scan.json"), {})
        jdump(os.path.join(sd, "manual.json"), {})
        rows = [rec(1, "N::t", "notice", "test", note), rec(2, "N::t", "notice", "test", note, "main"),
                rec(3, "W::t", "warning", "test", "Socket disconnected"), rec(4, "R::t", "risky", "test", eq),
                rec(5, "C::t", "warning", "test", covers)]
        with open(os.path.join(sd, "runs.jsonl"), "w", encoding="utf-8") as f:
            f.writelines(json.dumps({k: r[k] for k in ("run_id",) + RUN_FIELDS if k in r}) + "\n" for r in rows)
        write_failures(ns, [dict(r, kind="test", sig=sig_of("test", r["excerpt"])) for r in rows])
        stored = [json.loads(l) for l in open(os.path.join(sd, "failures.jsonl"), encoding="utf-8")]
        c["stored: a notice line of kind test, as before"] = any(
            o.get("section") == "notice" and o.get("kind") == "test" for o in stored)
        kinds = {(r["key"], r["kind"]) for r in load_failures(ns)}
        c["read: section notice gives kind notice, warning and risky stay test"] = kinds == {
            ("N::t", "notice"), ("W::t", "test"), ("R::t", "test"), ("C::t", "notice")}
        cmd_classify(ns)
        bl = jload(os.path.join(sd, "out", "backlog.json"))
        nid = f"N::t#{sig_of('test', note)}"
        e = bl.get(nid) or {}
        c["id: key#sig unchanged"] = e.get("key") == "N::t" and sig_of("notice", note) == sig_of("test", note)
        c["classify: real, notice reason"] = (e.get("kind"), e.get("classification"), e.get("reason")) == (
            "notice", "real", NOTICE_REASON)
        c["classify: kind notice whatever its occurrences"] = classify("A::t", "notice", [{"excerpt": eq, "_rerun": True}]) == (
            "real", NOTICE_REASON)
        maintained = re.compile(DEFAULT_MAINTAINED)
        feat = dict(e, classification="unknown", occurrences=[o for o in e.get("occurrences", []) if o["branch"] == "o:feat"])
        c["no suggestion, class unknown on one feature branch included"] = (
            not e.get("suggested") and not suggest_scope(feat, maintained) and suggest_scope(dict(feat, kind="test"), maintained))
        c["no candidate, class flaky override included"] = (candidate_scopes(e) == []
                                                            and candidate_scopes(dict(e, classification_override="flaky")) == [])
        c["board: new real in others/realsig, ruled in others/ruled"] = (
            board_group(e) == ["others", "realsig"] and board_group(dict(e, status="not-flaky")) == ["others", "ruled"])
    return c


def selftest_sig_path():
    """The signature of a message that names a relative path, read on Windows and on Linux: {check: passed}."""
    def same(a, b):
        return sig_of("test", a) == sig_of("test", b)
    return {
        "src\\Foo.php and src/Foo.php give one signature": same(
            "InvalidCast - src\\sub\\Foo.php:3:25 - bad", "InvalidCast - src/sub/Foo.php:3:25 - bad"),
        "two files keep two signatures": not same("src\\Foo.php is bad", "src/Bar.php is bad"),
        "a class name keeps its separators": normalise('Class "App\\Foo" not found') == 'Class "App\\Foo" not found',
        "an absolute Windows path is still <path>": normalise("in D:\\a\\app\\src\\Foo.php") == "in <path>",
    }


def selftest_flaky_patterns():
    """What the built-in flaky patterns take and leave, on a single failure of a maintained branch: {check: passed}."""
    eq = "Failed asserting that false is true."

    def cls(key, excerpt):
        return classify(key, "test", [{"excerpt": excerpt, "sha": "s1", "job_id": 1, "job": "Unit", "branch": "main"}])[0]
    return {
        "a transport that could not be reached is flaky": all(cls("N\\ATest::testA", x) == "flaky" for x in (
            "TransportException: Could not set up the AMPHP SQL transport.", "Could not count messages in AMPHP SQL.",
            'Could not acknowledge redis message "1-0".', "Could not send the message to AMPHP SQL.")),
        "an application's own Could not get is not": cls(
            "N\\ATest::testA", "InvalidArgumentException: Could not get class storage for splfileinfo") == "unknown",
        "false is true on a time or freshness test is flaky": all(cls(k, eq) == "flaky" for k in (
            "N\\HttpTest::testPause", "N\\CacheTest::testIsFreshWhenWritten", "N\\ConfigCacheTest::testBuild",
            "N\\StoreTest::testPutOffExpiration@a set", "N\\StoreTest::testKeepsTheTtl")),
        "false is true on another test is not": all(cls(k, eq) == "unknown" for k in (
            "N\\ConfigTest::testPaths", "N\\UserTest::testRefreshUser", "N\\ATest::testLittleThings",
            "N\\ATest::testValidCode@expiredCard")),
    }


def selftest_failed_command():
    """The excerpt of a Symfony Process failure carries what the command said: {check: passed}."""
    def excerpt(command, exit_, *output):
        text = ["There was 1 error:", "", "1) N\\CliTest::testRun", "Symfony\\Component\\Process\\Exception\\"
                f"ProcessFailedException: The command \"{command}\" failed.", "", f"Exit Code: {exit_}", "",
                "Working directory: /tmp/CliTest_a", "", "Output:", "================", *output, "",
                "/app/tests/CliTest.php:12"]
        return parse_phpunit(text, [None] * len(text), {})[0][1]["excerpt"]
    general = "1(General error)"
    a = excerpt("php8.2 app", general, "Loading...", "Uncaught Error: Call to undefined function foo() in /app/src/A.php:3")
    b = excerpt("php8.3 app", general, "Uncaught Error: Call to undefined function foo() in /other/src/A.php:9")
    c = excerpt("php8.2 app", general, "Uncaught Error: Call to undefined function bar() in /app/src/A.php:3")
    segv = excerpt("php8.2 app", "139(Segmentation violation)")
    return {
        "the error line before the command": a == (
            'ProcessFailedException: Uncaught Error: Call to undefined function foo() - The command "php8.2 app" failed.'),
        "one error, two PHP versions: one signature": sig_of("test", a) == sig_of("test", b),
        "two errors of one command: two signatures": sig_of("test", a) != sig_of("test", c),
        "an exit code other than General error is named": segv.startswith("ProcessFailedException: Segmentation violation - "),
        "nothing said: the message as PHPUnit prints it": excerpt("php8.2 app", general, "Loading...").startswith("Symfony\\"),
    }


def selftest_clear_fix():
    """`annotate --fixed-by ''`: {check: passed}."""
    import contextlib
    import io
    c = {}
    with tempfile.TemporaryDirectory() as sd, contextlib.redirect_stderr(io.StringIO()):
        ns = argparse.Namespace(dir=sd, repo=None)
        jdump(os.path.join(sd, "scan.json"), {})
        row = {"run_id": 1, "branch": "main", "workflow": "u.yml", "event": "push", "sha": "s1", "date": "2026-11-01"}
        with open(os.path.join(sd, "runs.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
        write_failures(ns, [dict(row, job_id=10, job="Unit", key="A::t", kind="test", section="failure", excerpt="boom",
                                 component=None, sig=sig_of("test", "boom"))])

        def annotate(**kw):
            cmd_annotate(argparse.Namespace(**{**dict.fromkeys(("status", "owner", "override", "notes", "append_notes",
                "board", "fixed_by", "merged_at", "fix_commit")), "dir": sd, "match": "^A::t#", "all_sigs": False, **kw}))
            return next(iter(jload(os.path.join(sd, "manual.json")).values()), {})
        m = annotate(status="fixed", notes="n", fixed_by="7", merged_at="2026-11-02", fix_commit=["main=abc"])
        c["recorded"] = m.get("fixed_by") == {"pr": 7, "merged_at": "2026-11-02", "commits": {"main": "abc"}}
        try:
            annotate(fixed_by="", merged_at="2026-11-03")
            c["'' with another fix field is refused"] = False
        except SystemExit:
            c["'' with another fix field is refused"] = "fixed_by" in next(iter(jload(os.path.join(sd, "manual.json")).values()))
        m = annotate(fixed_by="")
        c["'' removes the fix record and nothing else"] = "fixed_by" not in m and (m["status"], m["notes"]) == ("fixed", "n")
    return c


def selftest_broken_runs():
    """scan.json broken_run_max_entries: {check: passed}. Limit 2 in repository o/r; one job per run, its keys failed
    there. Runs 1 (fork head), 5 (fork head named 7.4) and 11 (a series branch) are broken; 2 (push on 7.4) and 4 (own
    PR head o:7.4) are on maintained branches; 3 holds A again; S fails in 10 to 13, a series across broken run 11."""
    global REPO
    import contextlib
    import io
    runs = {1: ("x:feat", "ABC"), 2: ("7.4", "DEF"), 3: ("x:feat2", "A"), 4: ("o:7.4", "GHI"), 5: ("x:7.4", "JKL"),
            10: ("x:s", "S"), 11: ("x:s", "SMN"), 12: ("x:s", "S"), 13: ("x:s", "S")}
    c, repo, cfg = {}, REPO, dict(CFG)
    try:
        with tempfile.TemporaryDirectory() as sd, contextlib.redirect_stderr(io.StringIO()) as err:
            ns = argparse.Namespace(dir=sd, repo=None, kb=os.path.join(sd, "KB.md"), strict=False, full=False)
            with open(os.path.join(sd, "runs.jsonl"), "w", encoding="utf-8") as f, \
                    open(os.path.join(sd, "allruns.jsonl"), "w", encoding="utf-8") as fa, \
                    open(os.path.join(sd, "failures.jsonl"), "w", encoding="utf-8") as ff:
                for rid, (branch, keys) in runs.items():
                    row = {"run_id": rid, "branch": branch, "workflow": "u.yml", "sha": f"s{rid}", "date": "2026-11-10",
                           "conclusion": "failure", "event": "push" if branch == "7.4" else "pull_request"}
                    f.write(json.dumps(dict(row, failed_job_ids=[rid * 10], parsed_job_ids=[rid * 10])) + "\n")
                    if branch == "x:s":
                        fa.write(json.dumps(dict(row, created_at=f"2026-11-10T{rid}:00:00Z", run_attempt=1)) + "\n")
                    for k in keys:
                        ff.write(json.dumps(dict(row, job_id=rid * 10, job="Unit", key=f"{k}::t", kind="test",
                                                 section="failure", excerpt="boom", component=None)) + "\n")

            def classify_with(**scan):
                jdump(os.path.join(sd, "scan.json"), {"repo": "o/r", **scan})
                load_repo_config(ns)
                cmd_classify(ns)
                bl = jload(os.path.join(sd, "out", "backlog.json"))
                return {e["key"][0]: e for e in bl.values()}, jload(os.path.join(sd, "out", "broken_runs.json"))
            b_id = f"B::t#{sig_of('test', 'boom')}"
            jdump(os.path.join(sd, "manual.json"), {b_id: {"status": "not-flaky", "owner": "t"}})
            cmd_parse(argparse.Namespace(**{**vars(ns), "full": True, "parse_cache": False}))
            bl, br = classify_with(broken_run_max_entries=2)
            c["runs above the limit off maintained branches are broken"] = [r["run_id"] for r in br["runs"]] == [1, 5, 11]
            c["an entry that failed in broken runs only leaves the backlog"] = not set("BCJKLMN") & set(bl)
            c["an entry keeps its occurrences outside broken runs"] = [o["run_id"] for o in bl["A"]["occurrences"]] == [3]
            c["a push on a maintained branch and an own PR head of one stay"] = set("DEFGHI") <= set(bl)
            c["a broken run is no pass between two failures of a series"] = (
                bl["S"]["classification"], [o["run_id"] for o in bl["S"]["occurrences"]]) == ("real", [10, 12, 13])
            c["counts"] = (br["entries_left_out"], br["records_left_out"], br["limit"]) == (7, 9, 2)
            c["a manual.json id left out is no orphan"] = ("no failures.jsonl record" not in err.getvalue()
                                                           and rebuild_diff(sd) == [])
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                cmd_seen(argparse.Namespace(dir=sd, run=1, job=None, key=None, excerpt=None, occurrences=0))
                cmd_seen(argparse.Namespace(dir=sd, run=None, job=50, key=None, excerpt=None, occurrences=0))
            c["seen names a left-out run, by run and by job"] = (out.getvalue().count("left out of the backlog, 3 entries")
                                                                 == 2)
            cmd_candidates(ns)
            with open(os.path.join(sd, "out", "candidates", "README.md"), encoding="utf-8") as f:
                c["the candidates README counts them"] = "Left out of the backlog: 3 runs" in f.read()
            bl, br = classify_with(broken_run_max_entries=0)
            c["0 turns it off"] = set("BCJKLMN") <= set(bl) and br["runs"] == []
            bl, br = classify_with()
            c["absent: the default limit"] = br["limit"] == BROKEN_RUN_MAX_ENTRIES and br["runs"] == []
    finally:
        REPO = repo
        apply_parser_config(cfg)
    return c


def selftest_gitlab():
    """scan.json "gitlab": {check: passed}. A fake server (project g/p) answers the listings, one item a page, and the
    JUnit files. Pipelines: 1 failed on `2.x`, K failed twice in it; 2 green, F failed then passed; 3 green, its failed job
    is allowed to fail; 4 failed on lint only; 5 a child of 6 ("nightly"), B names no test; 7 in a fork, for !9."""
    global REPO
    import contextlib
    import io
    import urllib.error

    import gitlab_source
    c, repo, cfg, saved = {}, REPO, dict(CFG), dict(_GITLAB)
    case = lambda name, inner="", file="/r/a/tests/WidgetTest.php": (
        f'<testcase name="{name.replace(chr(34), "&quot;")}" class="A\\WidgetTest" file="{file}">{inner}</testcase>')
    fail = lambda name, text, tag="failure": case(name, f'<{tag} type="E">A\\WidgetTest::{name}\n{text}\n\na.php:3</{tag}>')
    doc = lambda *cases: '<?xml version="1.0" encoding="UTF-8"?>\n<testsuites><testsuite>' + "".join(cases) + "</testsuite></testsuites>\n"
    try:
        # ---- the JUnit parser
        apply_parser_config({"data_set_in_key": True, "report_root": "^/r/"})
        recs, ok = parse_junit(doc(case("testOk"), fail("testK", "boom 12")) + doc(
            fail('testD with data set "x y"', "TypeError: no", "error"), fail("testD with data set #3", "no\x01pe")))
        c["junit: failure, error, data sets, several documents, a control character"] = ok and [
            (r["key"], r["section"], r["excerpt"], r["component"]) for r in recs] == [
            ("A\\WidgetTest::testK", "failure", "boom 12", "a/tests/WidgetTest.php"),
            ("A\\WidgetTest::testD@x y", "error", "TypeError: no", "a/tests/WidgetTest.php"),
            ("A\\WidgetTest::testD@3", "failure", "nope", "a/tests/WidgetTest.php")]
        js = ('<testcase name="opens the menu" classname="ui.menu"><{0}</testcase>').format
        c["junit: another runner, a stack is no message"] = [(r["key"], r["excerpt"]) for r in parse_junit(doc(
            js('failure message="Timed out">\n  at x.js:1</failure>'), js('error message="">\n  Error\n    at f (/r/x.js:1)</error>')))[0]] == [
            ("ui.menu::opens the menu", "Timed out"), ("ui.menu::opens the menu", "Error at f (/r/x.js:1)")]
        c["junit: a report cut short is not readable"] = parse_junit(doc(fail("testK", "x"))[:-30]) == ([], False)

        apply_parser_config({"infra": [["server is down", "INFRA server"]]})
        c["junit: an outage is one infra record per report, other failures stay"] = [(r["key"], r["kind"]) for r in parse_junit(
            doc(fail("testK", "x" * 300 + " server is down"), fail("testL", "boom"), fail("testM", "server is down")))[0]] == [
            ("INFRA server", "infra"), ("A\\WidgetTest::testL", "test")]
        apply_parser_config({"data_set_in_key": True, "report_root": "^/r/"})

        # ---- a fake server
        gid = lambda kind, n: f"gid://gitlab/Ci::{kind}/{n}"
        art = lambda n, t="JUNIT": {"nodes": [{"fileType": t, "downloadPath": f"/file/{n}"}]}
        def fj(n, name, retried=False, allow=False, report=True):
            return {"id": gid("Build", n), "name": name, "retried": retried, "allowFailure": allow,
                    "artifacts": art(n) if report else {"nodes": []}}
        page = lambda nodes, more=False, cur=None: {"pageInfo": {"hasNextPage": more, "endCursor": cur}, "nodes": nodes}
        def pl(n, status, source, ref, jobs, day="2026-01-02", project="g/p", **kw):
            return {"id": gid("Pipeline", n), "status": status, "source": source, "ref": ref, "sha": f"{n:040d}"[::-1],
                    "createdAt": f"{day}T0{n}:00:00Z", "updatedAt": f"{day}T1{n}:00:00Z", "project": {"fullPath": project},
                    "jobs": page(jobs), **kw}
        top = {k: None for k in ("sourceJob", "mergeRequest", "upstream")}
        pipelines = [
            pl(1, "FAILED", "push", "2.x", [fj(11, "Unit 1/2", True), fj(12, "Unit 1/2"), fj(13, "Lint")], **top),
            pl(2, "SUCCESS", "push", "2.x", [fj(21, "Unit 1/2", True)], **top),
            pl(3, "SUCCESS", "push", "2.x", [fj(31, "Unit next", allow=True)], **top),
            pl(4, "FAILED", "push", "2.x", [fj(41, "Lint")], **top),
            pl(5, "FAILED", "parent_pipeline", "1.5.x", [fj(51, "Browser", True), fj(52, "Browser")], sourceJob={"name": "nightly"},
               mergeRequest=None, upstream={"id": gid("Pipeline", 6), "source": "schedule", "ref": "1.5.x", "mergeRequest": None}),
            pl(8, "RUNNING", "push", "2.x", [], **top)]
        fork = pl(7, "FAILED", "merge_request_event", "2.x", [fj(71, "Unit 2/2", report=False)], project="fork/p", downstream=page([]))
        other = pl(9, "FAILED", "push", "2.x", [fj(91, "Unit 2/2")], project="fork/p", downstream=page([]))
        files = {11: doc(fail("testK", "boom")), 12: doc(fail("testK", "boom")), 21: doc(fail("testF", "slow")),
                 51: doc(case("testOk")), 52: ""}
        passed_jobs, asked, state = {2: ["Unit 1/2"]}, [], {"code": None, "retry_file": 0}

        def opener(req):
            path = req.full_url.split("gl.example.org", 1)[1]
            asked.append(path)
            if state["code"]:
                raise urllib.error.HTTPError(req.full_url, state["code"], "no", {}, None)
            if path.startswith("/file/"):
                return io.BytesIO(gzip.compress(files[int(path[6:])].encode()))
            d = json.loads(req.data)
            v, q = d["variables"], d["query"]
            at = int(v.get("after") or 0)
            one = lambda rows: page(rows[at:at + 1], at + 1 < len(rows), str(at + 1))
            if "statuses: [$status]" in q:
                n = int(v["id"].rsplit("/", 1)[1])
                got = {"pipeline": {"jobs": one([fj(1000 + i, x) for i, x in enumerate(["Other"] + passed_jobs.get(n, []))])}}
            elif "mergeRequests(" in q:
                got = {"mergeRequests": one([{"iid": "8", "targetBranch": "2.x", "pipelines": page([])},
                                             {"iid": "9", "targetBranch": "2.x", "pipelines": page([other], True, "0")}])}
            elif "mergeRequest(iid" in q:
                got = {"mergeRequest": {"pipelines": one([other, fork])}}
            else:
                got = {"pipelines": one([x for x in pipelines if (x["source"], x["status"]) == (v["source"], v["status"])])}
            return io.BytesIO(json.dumps({"data": {"project": got}}).encode())
        now = [0.0]
        def client(**kw):
            _GITLAB.clear()
            _GITLAB["client"] = gitlab_source.Client("gl.example.org", 0.5, opener, lambda: now[0],
                                                     lambda s: now.__setitem__(0, now[0] + s), **kw)
        with tempfile.TemporaryDirectory() as sd, contextlib.redirect_stderr(io.StringIO()):
            root = os.path.join(sd, "scans")
            ns = argparse.Namespace(dir=os.path.join(root, "gl"), repo=None, kb=os.path.join(sd, "KB.md"), strict=False, full=False,
                                    since="2026-01-01", until="2026-01-03", branches=[], skip_branches=[], jobs=1, force=False,
                                    refresh=False, all_runs=False, reruns=False, workflows=[], events=[])
            scan = {"repo": "g/p", "gitlab": {"host": "gl.example.org", "forks": True}, "events": ["push", "schedule", "merge_request_event"],
                    "test_jobs": "Unit|Browser", "since": "2026-01-01", "until": "2026-01-03", "base_branch": "2.x",
                    "parser": {"maintained_branches_regex": r"^(2|1\.5)\.x$", "report_root": "^/r/"}}
            def again(**extra):
                jdump(p(ns, "scan.json"), {**scan, **extra})
                load_repo_config(ns)
                cmd_parse(ns)
                cmd_classify(ns)
                return {e["key"]: e for e in jload(outp(ns, "backlog.json")).values()}
            jdump(p(ns, "scan.json"), scan)
            load_repo_config(ns)
            client()
            cmd_collect(ns)
            cmd_collect(argparse.Namespace(**{**vars(ns), "all_runs": True}))
            c["calls start `delay` apart"] = now[0] >= 0.5 * (len(asked) - 1)
            bl, runs, listed = again(), load_ledger(ns), load_allruns(ns)
            fixed = {"fixed_by": {"pr": 5}}
            c["a fix links to the tracker's issue"] = [fixed_url(fixed, {"tracker": {"issue": "https://t.example.org/node/{number}"}}),
                                                       fixed_url(fixed, {}), fixed_url({}, {})] == [
                {"fixed_url": "https://t.example.org/node/5"}, {"fixed_url": ""}, {}]
            c["pull-requests.json takes a merge request address"] = [bool(PR_REF.match(x)) for x in (
                "o/r#1", "https://gl.example.org/g/p/-/merge_requests/9", "https://gl.example.org/g/p", "http://x.y/g/p/-/merge_requests/9")] == [
                True, True, False, False]
            c["every page is read, a running pipeline and another project's push are not runs"] = sorted(listed) == [1, 2, 3, 4, 5, 7]
            c["only pipelines with a failed test job are read: no lint, no job allowed to fail"] = sorted(runs) == [1, 2, 5, 7] and not {
                "/file/13", "/file/31", "/file/41"} & set(asked)
            c["a child takes its parent's source and its trigger job's name"] = [runs[5].get(k) for k in (
                "event", "workflow", "branch", "parent", "conclusion")] == ["schedule", "nightly", "1.5.x", 6, "failure"]
            c["a merge request's run: !number, target branch, fork"] = [runs[7].get(k) for k in ("branch", "base", "project")] == [
                "!9", "2.x", "fork/p"]
            c["a failed attempt whose last attempt passed is flaky, a job that failed twice is not"] = (
                bl["A\\WidgetTest::testF"]["classification"], runs[2]["passed_on_retry_job_ids"],
                bl["A\\WidgetTest::testK"]["classification"], "passed_on_retry_job_ids" in runs[1]) == ("flaky", [21], "unknown", False)
            c["jobs that name no test"] = sorted((r["job_id"], r["section"]) for r in load_failures(ns) if r["kind"] == "unattributed") == [
                (51, "no failed test in the JUnit report"), (52, "no JUnit report"), (71, "no JUnit report")]
            cmd_report(ns)
            cmd_candidates(ns)
            with open(outp(ns, "BACKLOG.md"), encoding="utf-8") as f:
                text = f.read()
            jobs = [j["url"] for n in ("candidates.json", "others.json") for r in jload(outp(ns, "candidates", n)) for j in r["jobs"]]
            c["links name the project the pipeline ran in"] = (
                "https://gl.example.org/fork/p/-/pipelines/7" in text and "https://gl.example.org/fork/p/-/jobs/71" in jobs
                and "https://gl.example.org/g/p/-/jobs/21" in jobs and "github.com" not in text + "".join(jobs))
            c["the brief names the report's file"] = "- Test: `a/tests/WidgetTest.php`" in "".join(
                open(f, encoding="utf-8").read() for f in glob.glob(outp(ns, "candidates", "*testF*.md")))
            rows = failed_runs_by_day(api_failed_runs(scan, "2026-01-01", "2026-01-03"), runs, listed, scan, "2026-01-01", "2026-01-03")
            c["scan-report explains a pipeline with no failed test job"] = "every difference is expected" in rows[0] and "no failed test job: 1 (4)" in rows[-1]
            c["the inputs alone rebuild the same files"] = rebuild_diff(ns.dir, from_cache=True) == [] == rebuild_diff(ns.dir)
            # ---- known breakages: applied by classify, never stored
            rule = {"job": "^Browser$", "branch": r"1\.5\.x", "label": "old engine"}
            c["a known breakage takes the jobs that name no test"] = again(known_breakages=[rule])["BREAKAGE old engine"]["classification"] == "real"
            c["on its branch only, and it leaves with its rule"] = not any(
                k.startswith("BREAKAGE") for x in ([dict(rule, branch="2.x")], []) for k in again(known_breakages=x))
            # ---- a second collect
            del asked[:]
            client()
            cmd_collect(ns)
            c["a second collect reads nothing again"] = not any(a.startswith("/file/") for a in asked)
            pipelines[0]["updatedAt"], pipelines[0]["status"] = "2026-01-03T09:00:00Z", "SUCCESS"
            pipelines[0]["jobs"] = page([fj(11, "Unit 1/2", True), fj(12, "Unit 1/2", True)])
            passed_jobs[1] = ["Unit 1/2"]
            client()
            cmd_collect(ns)
            bl = again()
            c["a job retried after the first scan: read again, no download"] = (
                bl["A\\WidgetTest::testK"]["classification"], load_ledger(ns)[1]["conclusion"]) == ("flaky", "success") and not any(
                a.startswith("/file/") for a in asked)
            # ---- errors
            pipelines[1]["updatedAt"] = "2026-01-03T09:30:00Z"
            for code, kind in ((403, gitlab_source.Refused), (503, gitlab_source.Retryable)):
                client()
                state["code"], n = code, len(asked)
                try:
                    cmd_collect(ns)
                    c[f"HTTP {code}"] = False
                except (SystemExit, RuntimeError) as e:
                    c[f"HTTP {code}"] = type(e) is kind and len(asked) - n == (1 if code == 403 else 5)
            state["code"] = None
            # ---- the same commit in several pipelines
            o = lambda job, run, **kw: dict({"run_id": run, "job_id": job, "job": "Unit 1/2", "branch": "2.x", "sha": "s", "excerpt": "boom",
                                             "_t": 0, "_series": 0, "_rerun": False, "_attempt": (run, "Unit 1/2")}, **kw)
            why = lambda *occ: classify("A::t", "test", list(occ), rules={"maintained_branches_regex": r"^2\.x$"})[1]
            c["two attempts of a job are one job of the commit"] = (
                "3 jobs of the same commit" in why(o(1, 1), o(2, 2), o(3, 3)), "single occurrence" in why(o(1, 1), o(2, 1), o(3, 2)),
                "single occurrence" in why(*(o(i, i, _passed_too=True) for i in (1, 2, 3)))) == (True, True, True)
            c["versions: 11.5.x before 11.x before main"] = [branch_version(b) for b in ("11.5.x", "12.0.x", "11.x", "main", "7.4")] == [
                (11, 5), (12, 0), (11, 98), (99, 99), (7, 4)]
            # ---- the tracker's list
            url, seen = "https://t.example.org/l?tag=1", []
            tracker = {"url": url, "items": "list", "number": "nid", "title": "t", "state": "s", "created": "c", "closed": ["2"]}
            def fetch(u):
                seen.append(u)
                if u.endswith("=2"):
                    raise RuntimeError(f"{u}: HTTP 404")
                return json.dumps({"list": [{"nid": str(5 + len(seen)), "t": f"[random] WidgetTest::testF {len(seen)}", "s": "2", "c": "0"}]})
            issues = tracker_issues(ns, tracker, fetch=fetch)
            c["the tracker's list ends at a missing page and is read once a day"] = (
                [i["number"] for i in issues], [i["state"] for i in issues], tracker_issues(ns, tracker, fetch=None) == issues, len(seen)) == (
                [6, 7], ["closed", "closed"], True, 3)
            t = [{"title": "WidgetTest fails"}, {"title": "MyWidgetTest fails"}]
            c["an issue matches by its test class, as a word"] = tracker_matches(t, search_terms({"key": "A\\WidgetTest::testF"})) == t[:1]
    finally:
        REPO = repo
        GITLAB.clear()
        _GITLAB.clear()
        _GITLAB.update(saved)
        apply_parser_config(cfg)
    c["sig_rules leave with their configuration"] = len(SIG_RULES) == len(DEFAULT_SIG_RULES)
    return c


def returned_pairs(fn):
    """Every [group, subgroup] literal `fn` returns, both sides of a conditional expression taken: {(g, s)}."""
    import ast
    import inspect
    import itertools
    import textwrap

    def alts(node):
        if isinstance(node, ast.IfExp):
            return alts(node.body) + alts(node.orelse)
        if isinstance(node, ast.List):
            return [tuple(p) for p in itertools.product(*(alts(x) for x in node.elts))]
        return [node.value] if isinstance(node, ast.Constant) else [None]
    tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
    return {p for r in ast.walk(tree) if isinstance(r, ast.Return) and r.value is not None for p in alts(r.value)}


def method_path_covers(paths, f):
    """Whether METHOD-PATHS entries `paths` (a trailing / for a directory) cover the repository path `f`."""
    return any(f == p or (p.endswith("/") and f.startswith(p)) for p in paths)


def selftest_method_paths():
    """The method repository, a checkout that tracks no KNOWLEDGE.md at its root, tracks only METHOD-PATHS files;
    files listed from the repository root, with git. An analysis (KNOWLEDGE.md tracked) is not checked."""
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        top = subprocess.run(["git", "-C", here, "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                             check=True).stdout.strip()
        listed = subprocess.run(["git", "-C", top, "ls-files", "-z"], capture_output=True, text=True,
                                check=True).stdout.split("\0")
    except (OSError, subprocess.CalledProcessError):
        print("selftest method_paths: not a git work tree, tracked files not checked", file=sys.stderr)
        return {}
    c = {"method_path_covers: a directory entry covers its files, a file entry only itself": (
        method_path_covers(["a/", "b"], "a/x/y") and method_path_covers(["a/", "b"], "b")
        and not method_path_covers(["a/", "b"], "b/c") and not method_path_covers(["a/", "b"], "ab"))}
    if "KNOWLEDGE.md" in listed:
        return c
    with open(os.path.join(top, "METHOD-PATHS"), encoding="utf-8") as f:
        paths = [ln.strip() for ln in f if ln.strip() and not ln.startswith("#")]
    outside = sorted(f for f in listed if f and not method_path_covers(paths, f))
    if outside:
        print(f"selftest method_paths: no tracked KNOWLEDGE.md, so this is the method repository, and "
              f"{len(outside)} tracked files are not in METHOD-PATHS: {outside[:10]}", file=sys.stderr)
    c["method repository: every tracked file is in METHOD-PATHS"] = not outside
    return c


def selftest_progress():
    """Progress lines: threshold, counts, nesting, and what --quiet and stdout hold: {check: passed}."""
    global PROGRESS_EVERY, _ACTIVE_STEPS
    c, every, active = {}, PROGRESS_EVERY, _ACTIVE_STEPS
    try:
        _ACTIVE_STEPS = []
        c["nothing runs: no line"] = progress_line(1e9) is None
        with RunStep("scan: x") as top:
            top.start = 100.0
            items = with_progress("jobs", "abc")
            next(items), next(items)
            _ACTIVE_STEPS[1].start, _ACTIVE_STEPS[1].note = 105.0, "2 errors"
            c["under the threshold: no line"] = progress_line(100 + every / 2) is None
            c["steps nested, counted, timed"] = progress_line(120.0) == "... scan: x, 20 s > jobs 1/3 (2 errors), 15 s"
            c["the items are unchanged"] = list(items) == ["c"] and list(with_progress_of("r", 2, iter([1, 2]))) == [1, 2]
            c["a finished step leaves"] = [x.label for x in _ACTIVE_STEPS] == ["scan: x"]
        try:
            with RunStep("fails"):
                raise ValueError
        except ValueError:
            c["a failed step leaves"] = _ACTIVE_STEPS == []
    finally:
        PROGRESS_EVERY, _ACTIVE_STEPS = every, active
    # the real command line: a slow command, with and without --quiet, before or after the command name
    code = ("import sys, time; sys.path.insert(0, sys.argv.pop(1)); import flaky_scan as f; f.PROGRESS_EVERY = 0.05\n"
            "def slow(args):\n    with f.RunStep('slow', 2):\n        time.sleep(0.6)\n    print('{}')\n"
            "f.cmd_pages = slow; f.main()")
    def run(*argv):
        return subprocess.Popen([sys.executable, "-B", "-c", code, os.path.dirname(os.path.abspath(__file__)), *argv],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    loud, before, after = [x.communicate() for x in (run("pages", "--out", "x"), run("--quiet", "pages", "--out", "x"),
                                                     run("pages", "--out", "x", "--quiet"))]
    c["progress on stderr by default"] = "... slow 0/2" in loud[1]
    c["stdout holds the result only"] = loud[0] == before[0] == after[0] == "{}\n"
    c["--quiet, before or after the command: no line"] = before[1] == after[1] == ""
    return c


def selftest_board_groups():
    """BOARD_GROUPS against what board_group returns and what the site's page lists: {check: passed}."""
    c = {}
    returned = returned_pairs(board_group)
    c["board_group returns only BOARD_GROUPS pairs, each of them"] = returned == set(BOARD_GROUPS)
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "board", "pages", "index.html"), encoding="utf-8") as f:
        html = f.read()
    subs = set(re.findall(r'<details class="cd-sub" data-g="([^"]+)" data-s="([^"]+)"', html))
    cards = {(g, "") for g in re.findall(r'<details class="cd-g" data-g="([^"]+)" data-cards', html)}
    shown = {(g, x) for g, s in BOARD_GROUPS for x in SITE_SPLITS.get((g, s), (s,))}
    c["board/pages/index.html lists every BOARD_GROUPS pair, SITE_SPLITS applied, and no other"] = (
        shown <= subs | cards and subs <= shown and {g for g, s in SITE_SPLITS if not s} <= {g for g, _ in cards})
    prs = {"fix-1": "o/r#7", "fix-2": "https://gitlab.example.org/o/r/-/merge_requests/9"}
    c["every stage of the board has a state, every state a fold"] = {
        (stage, pr): site_group({"group": ["board", ""], "board": "fix-1" if pr else "fix-3"}, prs, {"fix-1": st, "fix-3": st})[1]
        for stage, st in STAGE_STATES.items() for pr in (True, False)} == {
        **{(x, pr): "open" if pr else "wip" for x in ("investigating", "fix-proposed", "in-review", "rework", "green") for pr in (True, False)},
        **{(x, pr): "open" for x in ("created", "ci-failed", "waiting-for-review", "commented", "commented-action", "requested-change")
           for pr in (True, False)},
        **{(x, pr): f for x, f in (("on-hold", "hold"), ("maintainer-hold", "hold"), ("merged", "merged"), ("already-fixed", "release"),
                                   ("already-open", "already-open"),
                                   ("dropped", "release")) for pr in (True, False)},
        ("rejected", True): "closed", ("rejected", False): "release"}
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "board", "index.html"), encoding="utf-8") as f:
        stages = re.search(r"const STAGES = \[([^\]]*)\]", f.read())
    c["STAGE_STATES holds the board page's stages"] = set(re.findall(r"'([^']+)'", stages.group(1))) == set(STAGE_STATES)
    c["no state read: the pull request decides"] = [site_group({"group": ["board", ""], "board": b}, prs, {})[1] for b in ("fix-1", "fix-3")] == [
        "open", "wip"]

    def fixed(states=None, **kw):
        return site_group({"group": ["others", "fixed"], "repo": "o/r", **kw}, prs, states or {})[1]
    done = {"fix-1": "merged", "fix-2": "merged"}
    c["fixed here: by the pull request, whatever the record"] = [
        fixed(fixed_pr=7), fixed(done, fixed_pr=8, board="fix-1"), fixed(fixed_pr=7, repo="x/y"), fixed(fixed_pr=7, repo="O/R")] == [
        "fixed-here", "fixed-elsewhere", "fixed-elsewhere", "fixed-here"]
    c["fixed here: by the record when there is no number, or an issue's"] = [
        fixed(done, fixed_pr=0, board="fix-1"), fixed(fixed_pr=0, board="fix-1"), fixed(done, fixed_pr=7, fixed_url="", board="fix-2"),
        fixed(done, fixed_pr=7, fixed_url="")] == ["fixed-here", "fixed-elsewhere", "fixed-here", "fixed-elsewhere"]
    c["other groups stay"] = site_group({"group": ["ci", "fix"], "board": "fix-1"}, prs, done) == ["ci", "fix"]
    return c


def selftest_pages():
    """`pages` in a throwaway analysis: {check: passed}. Directory `one` holds a flaky entry on board record fix-1 and a
    real one; `x`, under selftest/configs/, and `two`, not tracked, are not scan directories of the site."""
    global REPO
    import contextlib
    import io
    from xml.etree import ElementTree
    def found(x):
        return [t for _, t in private_texts(x)]
    c = {"private text: an id after a line break": found({"a": ["note\ntrig_abcdefghijkl"]}) == ["trig_abcdefghijkl"],
         "private text: an address, session and task ids, tokens": len(found([
             "https://claude" + ".ai/x", "session_01" + "a" * 22, "local_0a1b2c3d-", "cse_" + "a" * 12, "ghp_" + "a" * 36,
             "github_pat_" + "a" * 22, "sk-ant-" + "a" * 12])) == 7,
         "private text: PHP's session functions pass": found(["T::t@session_regenerate_id: {", "session_start()", "local_x"]) == []}
    real = {}
    for n in ("index.html", "icon.svg"):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "board", "pages", n), encoding="utf-8") as f:
            real[n] = f.read()
    try:
        ElementTree.fromstring(real["icon.svg"])
        c["icon.svg is well formed, each colour mark once"] = all(real["icon.svg"].count(m) == 1 for m in ICON_MARKS.values())
    except ElementTree.ParseError:
        c["icon.svg is well formed, each colour mark once"] = False
    c["the page links icon.svg and its policy lets it load"] = (
        f'<link rel="icon" type="image/svg+xml" href="icon.svg?v={BUILD_MARK}">' in real["index.html"]
        and "img-src 'self'" in real["index.html"])
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "board", "index.html"), encoding="utf-8") as f:
        c["the board page draws icon.svg"] = real["icon.svg"][real["icon.svg"].find("<g "):real["icon.svg"].find("</svg>")].strip() in f.read()
    repo, cfg, env = REPO, dict(CFG), os.environ.pop("GITHUB_REPOSITORY", None)
    try:
        with tempfile.TemporaryDirectory() as fx:
            here, out = os.path.join(fx, "flaky-scan"), os.path.join(fx, "site")
            os.makedirs(os.path.join(fx, "board", "pages"))
            for n in PAGE_FILES:
                with open(os.path.join(fx, "board", "pages", n), "w", encoding="utf-8") as f:
                    f.write(f"{n} v={BUILD_MARK}\n" + (" ".join(ICON_MARKS.values()) if n == "icon.svg" else ""))

            def git(*a):
                return subprocess.run(["git", "-C", fx, "-c", "user.name=t", "-c", "user.email=t@example.org", "-c",
                                       "commit.gpgsign=false", *a], capture_output=True, text=True, check=True).stdout.strip()

            def build(name="site"):
                with contextlib.redirect_stderr(io.StringIO()):
                    try:
                        cmd_pages(argparse.Namespace(out=os.path.join(fx, name)), here)
                        return ""
                    except SystemExit as ex:
                        return str(ex)

            def state(name):
                d = os.path.join(here, name)
                jdump(os.path.join(d, "scan.json"), {"repo": "o/r", "until": "2026-11-20"})
                return d
            one = state("one")
            state("selftest/configs/x")
            with open(os.path.join(one, "runs.jsonl"), "w", encoding="utf-8") as f, \
                    open(os.path.join(one, "failures.jsonl"), "w", encoding="utf-8") as ff:
                for rid, key, excerpt in ((1, "A::t", "Idle timeout reached"), (2, "A::t", "Idle timeout reached"),
                                          (3, "R::t", 'Class "Foo" not found')):
                    row = {"run_id": rid, "branch": f"x:b{rid}", "workflow": "u.yml", "sha": f"s{rid}", "date": f"2026-11-1{rid}",
                           "conclusion": "failure", "event": "pull_request"}
                    f.write(json.dumps(dict(row, failed_job_ids=[rid], parsed_job_ids=[rid])) + "\n")
                    ff.write(json.dumps(dict(row, job_id=rid, job="Unit", key=key, kind="test", sig=sig_of("test", excerpt),
                                             section="failure", excerpt=excerpt, component=None)) + "\n")
            manual = os.path.join(one, "manual.json")
            jdump(manual, {f"A::t#{sig_of('test', 'Idle timeout reached')}": {"status": "fix-proposed", "board": "fix-1",
                                                                              "classification_override": "flaky", "stray": 1}})
            with open(manual, encoding="utf-8") as f:
                before = f.read()
            with open(os.path.join(fx, ".gitignore"), "w", encoding="utf-8") as f:
                f.write("out/\nsite*/\n")
            prs = os.path.join(here, "pull-requests.json")
            jdump(prs, {"fix-1": "o/r#7"})
            git("init", "-q")
            git("add", "-A")
            git("commit", "-q", "-m", "x")
            state("two")
            c["builds"] = build() == ""
            got = {n: jload(os.path.join(out, "data", n + ".json")) or {"meta": {}, "rows": []}
                   for n in ("candidates", "others", "groups", "realsig", "pipe")}
            commit = git("rev-parse", "HEAD")
            c["tracked directories only"] = [r["dir"] for r in got["pipe"]["rows"]] == ["one"]
            with contextlib.redirect_stderr(io.StringIO()):
                pipes = repo_pipes(tracked_state_dirs(here))
            c["pipe --all: one row per repository, its oldest day"] = [
                (k, v["at"], v["dirs"]) for k, v in pipes.items()] == [("o/r", "2026-11-20", ["one"])]
            c["manual.json is not rewritten"] = open(manual, encoding="utf-8").read() == before
            c["meta: plain values, no repository outside Actions"] = (
                got["others"]["meta"].get("commit"), got["others"]["meta"].get("realsig"), got["others"]["meta"].get("realsig_by_dir"),
                got["others"]["meta"].get("repository")) == (commit, 1, [{"dir": "one", "repo": "o/r", "entries": 1}], "")
            c["the pull request on the row and on the card"] = [
                x.get("pr") for n in ("candidates", "groups") for x in got[n]["rows"]] == ["o/r#7", "o/r#7"]
            c["real bug records apart, trimmed"] = ([r["test"] for r in got["realsig"]["rows"]] == ["R::t"] and not any(
                k in r for r in got["realsig"]["rows"] for k in (*BOARD_DROPPED, "board")) and got["others"]["rows"] == [])
            def text(n):
                with open(os.path.join(out, n), encoding="utf-8") as f:
                    return f.read()
            c["the page carries the commit"] = all(text(n).startswith(f"{n} v={commit}\n") for n in PAGE_FILES)
            c["no site.json: a grey icon"] = text("icon.svg").endswith("\n#4a4f5a #d5d8de")
            site = os.path.join(here, "site.json")
            jdump(site, {"icon": {"light": "#009cde", "dark": "#009cdf"}})
            build()
            c["the icon takes the colours of site.json"] = text("icon.svg").endswith("\n#009cde #009cdf")
            stopped = []
            for bad in ({"icon": {"light": "blue", "dark": "#009cde"}}, {"icno": ICON_DEFAULT}, {}, []):
                jdump(site, bad)
                stopped.append("site.json" in build("site2"))
            c["a malformed site.json stops it"] = all(stopped)
            os.remove(site)
            c["no fix-states.json: no date, the pull request decides"] = (
                got["groups"]["meta"].get("states_read_on"), [r["group"] for r in got["groups"]["rows"]]) == ("", [["board", "open"]])
            states = os.path.join(here, "fix-states.json")
            jdump(states, {"read_on": "2026-12-24", "states": {"fix-1": "hold"}})
            build()
            g = jload(os.path.join(out, "data", "groups.json"))
            c["the state read from the board, and its day"] = (g["meta"]["states_read_on"], [r["group"] for r in g["rows"]]) == (
                "2026-12-24", [["board", "hold"]])
            jdump(states, {"read_on": "2026-12-24", "states": {"fix-1": "on-hold"}})
            c["a board stage, not a state, stops it"] = "fix-1" in build("site2")
            os.remove(states)
            os.environ["GITHUB_REPOSITORY"] = "o/kb"
            build()
            c["repository from Actions"] = jload(os.path.join(out, "data", "pipe.json"))["meta"]["repository"] == "https://github.com/o/kb"
            jdump(prs, {"fix-1": "https://github.com/o/r/pull/7"})
            c["a malformed pull request stops it"] = "fix-1" in build("site2")
            jdump(prs, {})
            jdump(manual, {"R::t#" + sig_of("test", 'Class "Foo" not found'): {"notes": "see\ntrig_abcdefghijkl"}})
            c["an uncommitted change stops it"] = "one/manual.json" in build("site2")
            git("commit", "-q", "-am", "y")
            c["private text stops it, nothing written"] = "private text" in build("site2") and not os.path.exists(os.path.join(fx, "site2"))
    finally:
        REPO = repo
        apply_parser_config(cfg)
        os.environ.pop("GITHUB_REPOSITORY", None)
        if env is not None:
            os.environ["GITHUB_REPOSITORY"] = env
    return c


def selftest_claim():
    """`claim` in two clones of a throwaway bare repository: {check: passed}. Competing pushes come from a pre-push
    hook, which runs after git has read the remote's main, so the remote itself rejects the claim."""
    global REPO
    c = {}
    repo, cfg, old = REPO, dict(CFG), dict(os.environ)
    for k in [k for k in os.environ if k.startswith("GIT_")]:
        del os.environ[k]
    os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    try:
        with tempfile.TemporaryDirectory() as fx:
            a, b = os.path.join(fx, "a"), os.path.join(fx, "b")

            def git(d, *g):
                return subprocess.run(["git", "-C", d, *g], capture_output=True, text=True, check=True).stdout.strip()

            def clone(d):
                subprocess.run(["git", "clone", "-q", os.path.join(fx, "o.git"), d], capture_output=True, check=True)
                for k, v in (("user.name", "t"), ("user.email", "t@example.org"), ("commit.gpgsign", "true"),
                             ("gpg.program", "false"), ("merge.autoStash", "true")):
                    git(d, "config", k, v)

            def run(what, board, d=a, sd="one"):
                try:
                    return claim(argparse.Namespace(dir=os.path.join(d, "flaky-scan", sd), what=what, board=board))
                except SystemExit as ex:
                    return 1, str(ex)

            def published(name, sd="one"):
                return json.loads(git(os.path.join(fx, "o.git"), "show", f"main:flaky-scan/{sd}/{name}"))

            def write(d, path, text):
                with open(os.path.join(d, path), "w", encoding="utf-8") as f:
                    f.write(text)

            def compete(script, once=True):  # in clone b, just before a's push
                hook = os.path.join(a, ".git", "hooks", "pre-push")
                write(a, ".git/hooks/pre-push", "#!/bin/sh\n" + ("rm \"$0\"\n" if once else "") + "unset $(git rev-parse --local-env-vars)\n"
                      f"cd '{b}' && git pull -q --no-rebase origin main && {script} && git -c commit.gpgsign=false commit -qam other "
                      "&& git push -q origin main\n")
                os.chmod(hook, 0o755)
            subprocess.run(["git", "init", "-q", "--bare", "-b", "main", os.path.join(fx, "o.git")], check=True)
            clone(b)
            one, two = (os.path.join(b, "flaky-scan", n) for n in ("one", "two"))
            jdump(os.path.join(one, "scan.json"), {"repo": "o/r"})
            jdump(os.path.join(two, "scan.json"), {"repo": "o/r", "inherit_decisions_from": "one"})
            jdump(os.path.join(one, "causes.json"), {s: {"title": "T", "mechanism": "M", "evidence": [], "board": ""}
                                                      for s in ("c1", "c2", "c3", "c4", "c5", "c6", "c7", "c8", "c9", "c10", "c11", "c12", "c13", "c14")})
            jdump(os.path.join(two, "causes.json"), {"c10": {"title": "T", "mechanism": "M", "board": "fix-42"},
                                                     "c11": {"title": "T", "mechanism": "M", "board": ""}})
            rows = [{"run_id": i, "job_id": i, "job": "Unit", "branch": "main", "workflow": "u.yml", "event": "push", "sha": f"s{i}",
                     "date": "2026-11-11", "key": k, "kind": "test", "section": "failure", "excerpt": "Idle timeout reached",
                     "component": None, "sig": sig_of("test", "Idle timeout reached")}
                    for i, k in enumerate(("N\\A::t", "N\\B::t", "N\\C::t", "N\\D::t", "N\\E::t", "N\\F::t", "N\\H::t", "N\\G::t"), 1)]
            eid = {r["key"][2]: f"{r['key']}#{r['sig']}" for r in rows}
            for d, rs in ((one, rows[:7]), (two, rows)):  # G is in two only
                write(d, "runs.jsonl", "".join(json.dumps({k: r[k] for k in ("run_id", "branch", "workflow", "event", "sha", "date")}
                                                          | {"conclusion": "failure", "failed_job_ids": [r["job_id"]],
                                                             "parsed_job_ids": [r["job_id"]]}) + "\n" for r in rs))
                write_failures(argparse.Namespace(dir=d), rs)
            jdump(os.path.join(one, "manual.json"), {eid["C"]: {"status": "triaged", "cause": "c1"},
                                                     eid["D"]: {"status": "triaged", "cause": "c8", "board": "fix-40"},
                                                     eid["F"]: {"status": "triaged", "cause": "c9"},
                                                     "y#0": {"status": "triaged", "cause": "c14"},
                                                     "old#0": {"status": "fixed", "cause": "c2", "board": "fix-44"}})
            jdump(os.path.join(two, "manual.json"), {eid["E"]: {"board": "fix-41"}, eid["H"]: {"status": "fixed", "board": "fix-46"},
                                                     "y#0": {"status": "triaged", "board": "fix-45"},
                                                     "x#0": {"status": "triaged", "cause": "c12", "board": "fix-43"}})
            write(b, "note.txt", "1\n")
            write(b, ".gitignore", "out/\n")
            git(b, "add", "-A")
            git(b, "-c", "commit.gpgsign=false", "commit", "-qm", "x")
            git(b, "push", "-q", "origin", "HEAD:main")
            clone(a)

            # another session's work in the shared checkout: edited, staged and untracked files
            write(a, "note.txt", "edited\n")
            write(a, "staged.txt", "staged\n")
            git(a, "add", "staged.txt")
            write(a, "new.txt", "new\n")
            dirty = git(a, "status", "--porcelain")
            c["a cause is claimed"] = run("c1", "fix-1") == (0, "claimed: c1 is fix-1") and published("causes.json")["c1"]["board"] == "fix-1"
            c["the commit: one file, its author, unsigned, no trailer"] = git(
                a, "log", "-1", "--format=%an <%ae>|%cn|%G?|%B", "--name-only", "origin/main").split() == (
                "t <t@example.org>|t|N|[A] one: fix-1 claims c1 flaky-scan/one/causes.json".split())
            c["an entry is claimed by its id"] = (run(eid["A"], "fix-2") == (0, f"claimed: {eid['A']} is fix-2")
                                                  and published("manual.json")[eid["A"]] == {"board": "fix-2"})
            c["other sessions' files are left as they were"] = (git(a, "status", "--porcelain") == dirty and git(
                a, "rev-parse", "HEAD") == git(a, "rev-parse", "origin/main") and git(a, "stash", "list") == "")
            tip = git(a, "rev-parse", "origin/main")
            c["already taken: a cause, an entry, a member, a sibling's entry"] = [
                run(*x) for x in (("c1", "fix-9"), ("A::t#", "fix-9"), ("C::t#", "fix-9"), (eid["A"], "fix-9", a, "two"))] == [
                (CLAIM_TAKEN, f"already taken: {w} is {i}") for w, i in (("c1", "fix-1"), (eid["A"], "fix-2"), (eid["C"], "fix-1"),
                                                                       (eid["A"], "fix-2"))]
            c["already taken: a cause whose open member has a record"] = run("c8", "fix-9") == (
                CLAIM_TAKEN, "already taken: c8 is fix-40")
            c["already taken in the directory that inherits: a cause, two members, an entry"] = [
                run(w, "fix-9") for w in ("c10", "c12", "c14", "E::t#")] == [(CLAIM_TAKEN, f"already taken: {w} is {i}") for w, i in (
                    ("c10", "fix-42"), ("c12", "fix-43"), ("c14", "fix-45"), (eid["E"], "fix-41"))]
            c["the same id again"] = [run(*x)[0] for x in (("c1", "fix-1"), (eid["A"], "fix-2"))] == [0, 0]
            c["refused: unknown, ambiguous, no regex, a member, the sibling's cause or entry, a record in use, a bad id"] = [
                (r[0], w in r[1]) for r, w in ((run("nope", "fix-9"), "no cause nope"), (run("::t#", "fix-9"), "got 7"),
                                               (run("[#", "fix-9"), "no regex"), (run("F::t#", "fix-9"), "belongs to cause c9 (one)"),
                                               (run("B::t#", "fix-9", a, "two"), "claim it there"),
                                               (run("c2", "fix-9", a, "two"), "claim it there"),
                                               (run("c11", "fix-9", a, "two"), "claim it there"),
                                               (run("c2", "fix-1"), "held by cause c1"), (run("c2", "fix-9\n"), "looks like"))] == [(1, True)] * 9
            c["none of these wrote anything"] = (git(b, "ls-remote", "origin", "main").split()[0], git(a, "rev-parse", "HEAD")) == (tip, tip)

            c["an entry only the inheriting directory has"] = run("G::t#", "fix-12", a, "two")[0] == 0 and published(
                "manual.json", "two")[eid["G"]] == {"board": "fix-12"}
            c["a closed decision of the inheriting directory does not block"] = run("H::t#", "fix-47")[0] == 0 and published(
                "manual.json")[eid["H"]] == {"board": "fix-47"}
            show, before = git_show, git(os.path.join(fx, "o.git"), "rev-parse", "main")
            globals()["git_show"] = lambda d, rev, n: None if n.endswith("one/manual.json") else show(d, rev, n)
            try:
                r = run("B::t#", "fix-10")
            finally:
                globals()["git_show"] = show
            c["a file of main that git cannot read stops it"] = (
                r[0], "cannot read" in r[1], git(os.path.join(fx, "o.git"), "rev-parse", "main")) == (1, True, before)
            compete("echo 2 > note2.txt && git add note2.txt")
            c["push rejected by an unrelated commit: claimed on top of it (a cause whose fixed member had a record)"] = run("c2", "fix-3")[0] == 0 and (
                published("causes.json")["c2"]["board"], git(a, "log", "-2", "--format=%s", "origin/main").split("\n")) == (
                "fix-3", ["[A] one: fix-3 claims c2", "other"])
            edit = "python3 -c \"import json;f='flaky-scan/one/{0}.json';d=json.load(open(f));d.setdefault({1!r},{{}})['board']='{2}';" \
                   "json.dump(d,open(f,'w'))\""
            compete(edit.format("causes", "c3", "fix-4"))
            before = git(a, "rev-parse", "HEAD")
            c["push rejected by a competing claim: a cause"] = run("c3", "fix-5") == (CLAIM_TAKEN, "already taken: c3 is fix-4")
            c["the losing claim is nowhere"] = (published("causes.json")["c3"]["board"], git(a, "rev-parse", "HEAD"),
                                                git(a, "status", "--porcelain")) == ("fix-4", before, dirty)
            compete(edit.format("causes", "c4", "fix-6"))
            c["push rejected by a claim of another cause: both kept"] = run("c5", "fix-7")[0] == 0 and [
                published("causes.json")[s]["board"] for s in ("c4", "c5")] == ["fix-6", "fix-7"]
            real, state = claim_git, {"push": 0, "lost": False}

            def fake(cwd, *g, **kw):  # a push that lands before git reads main, then one whose answer is lost
                if g[0] == "push" and not state["lost"]:
                    state["push"] += 1
                    if state["push"] == 1:
                        git(b, "pull", "-q", "--no-rebase", "origin", "main")
                        git(b, "-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", "between")
                        git(b, "push", "-q", "origin", "main")
                    else:
                        state["lost"] = real(cwd, *g, **kw).returncode == 0
                        return subprocess.CompletedProcess(g, 128, "", "lost")
                if g[0] == "ls-remote" and state["lost"]:
                    return subprocess.CompletedProcess(g, 128, "", "no network")
                return real(cwd, *g, **kw)
            globals()["claim_git"] = fake
            try:
                r = run("B::t#", "fix-10")
            finally:
                globals()["claim_git"] = real
            c["a push between the read of main and ours is kept; a lost answer is not called unclaimed"] = (
                state["push"], r[0], "not known if claimed" in r[1], git(os.path.join(fx, "o.git"), "log", "-2", "--format=%s", "main")) == (
                2, 1, True, f"[A] one: fix-10 claims {eid['B']}\nbetween")
            compete("date +%N >> note2.txt", once=False)
            r = run("c6", "fix-8")
            c["attempts are bounded"] = r[0] == 1 and f"{PUSH_ATTEMPTS} attempts" in r[1] and not published("causes.json")["c6"]["board"]
            write(a, ".git/hooks/pre-push", "#!/bin/sh\necho not allowed >&2\nexit 1\n")
            r = run("c6", "fix-8")
            c["a push refused for another reason stops at once"] = r[0] == 1 and "not allowed" in r[1]
            os.unlink(os.path.join(a, ".git", "hooks", "pre-push"))

            # checkouts main cannot be merged into: the claim is published, the checkout stays as it is
            git(a, "stash", "-q", "-u")
            git(a, "stash", "drop", "-q")
            git(a, "pull", "-q", "origin", "main")
            write(a, "flaky-scan/one/causes.json", "{}\n")
            r = run("c6", "fix-8")
            c["the file itself is being edited: kept, and said"] = (r[0], "not updated" in r[1], open(os.path.join(
                a, "flaky-scan/one/causes.json")).read(), published("causes.json")["c6"]["board"]) == (0, True, "{}\n", "fix-8")
            git(a, "-c", "commit.gpgsign=false", "commit", "-qam", "conflicting")
            head = git(a, "rev-parse", "HEAD")
            r = run("c7", "fix-9")
            c["a branch with its own commit: neither published nor merged"] = (
                r[0], "commits of its own" in r[1], git(a, "rev-parse", "HEAD"), git(a, "status", "--porcelain"), os.path.exists(
                    os.path.join(a, ".git", "MERGE_HEAD"))) == (0, True, head, "", False) and (
                published("causes.json")["c7"]["board"] == "fix-9" and "conflicting" not in git(a, "log", "--format=%s", "origin/main"))
            git(a, "checkout", "-qb", "worker", "origin/main~1")
            head, lock = git(a, "rev-parse", "HEAD"), os.path.join(a, ".git", "index.lock")
            write(a, ".git/index.lock", "")
            r = run(eid["B"], "fix-10")
            os.unlink(lock)
            c["another git process holds the index: the checkout stays as it is, no merge half done"] = (
                r[0], r[1].endswith("index.lock': File exists."), git(a, "rev-parse", "HEAD"), git(a, "status", "--porcelain"),
                os.path.exists(os.path.join(a, ".git", "MERGE_HEAD"))) == (0, True, head, "", False)
            c["a worktree branch behind main is fast-forwarded"] = (
                run(eid["B"], "fix-10") == (0, f"claimed: {eid['B']} is fix-10 (already on main)")
                and git(a, "rev-parse", "worker") == git(a, "rev-parse", "origin/main"))
            git(a, "checkout", "-q", "--detach", "origin/main")
            head, r = git(a, "rev-parse", "HEAD"), run("c13", "fix-13")
            c["a detached HEAD (a rebase, say) stays where it is"] = (r[0], "detached HEAD" in r[1], git(a, "rev-parse", "HEAD"),
                                                                    published("causes.json")["c13"]["board"]) == (0, True, head, "fix-13")
            git(a, "config", "--unset", "user.email")
            os.environ["EMAIL"] = "guessed@example.org"
            r = run("c9", "fix-11")
            c["no commit identity: refused"] = r[0] == 1 and "commit-tree failed" in r[1] and not published("causes.json")["c9"]["board"]
    finally:
        os.environ.clear()
        os.environ.update(old)
        REPO = repo
        apply_parser_config(cfg)
    return c


def selftest_close():
    """`close` in a clone of a throwaway bare repository, with a fake `gh`: {check: passed}. Directory `two` takes `one`'s
    decisions, `other` scans another repository. How the commit is built and pushed: selftest_claim."""
    global REPO
    c = {}
    repo, cfg, old, real_gh = REPO, dict(CFG), dict(os.environ), gh
    for k in [k for k in os.environ if k.startswith("GIT_")]:
        del os.environ[k]
    os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    pulls = {11: ("7.4", "2026-12-10"), 12: ("7.4", "2026-12-10"), 13: ("7.4", None), 14: ("8.2", "2026-12-11"), 15: ("8.2", "2026-12-12")}

    def fake_gh(path):
        n = int(path.rsplit("/", 1)[1])
        if n not in pulls:
            raise RuntimeError("HTTP 403")
        base, day = pulls[n]
        return json.dumps({"number": n, "state": "closed", "merged_at": day and day + "T10:00:00Z", "base": {"ref": base},
                           "merge_commit_sha": f"{n:x}" * 40})

    def fixed(n, commits=None):
        base, day = pulls[n]
        return {"pr": n, "merged_at": day + "T10:00:00Z", "commits": commits or {base: (f"{n:x}" * 40)[:11]}}
    try:
        globals()["gh"] = fake_gh
        with tempfile.TemporaryDirectory() as fx:
            a, here, bare = os.path.join(fx, "a"), os.path.join(fx, "a", "flaky-scan"), os.path.join(fx, "o.git")

            def git(d, *g):
                return subprocess.run(["git", "-C", d, *g], capture_output=True, text=True, check=True).stdout.strip()

            def write(path, text):
                os.makedirs(os.path.dirname(os.path.join(a, path)), exist_ok=True)
                with open(os.path.join(a, path), "w", encoding="utf-8") as f:
                    f.write(text)

            def run(*ids, **opt):
                ns = argparse.Namespace(**{**dict.fromkeys(("others", "pr", "also", "log", "log_file", "fixed_by", "merged_at",
                                                            "fix_commit", "list")), "ids": list(ids), **opt})
                try:
                    return close(ns, here)
                except SystemExit as ex:
                    return "exit", [str(ex)]

            def show(path):
                return git(bare, "show", f"main:{path}")

            def entry(d, k):
                return json.loads(show(f"flaky-scan/{d}/manual.json"))[ids[k]]
            sig = sig_of("test", "Idle timeout reached")
            ids = {k: f"N\\{k}::t#{sig}" for k in "ABCDEFGHIJKLMO"}

            def state(d, scan, manual, causes, failures):
                for n, x in (("scan", scan), ("manual", {ids[k]: m for k, m in manual.items()}), ("causes", causes)):
                    jdump(os.path.join(here, d, f"{n}.json"), x)
                rows = [{"run_id": i, "job_id": i, "job": "Unit", "branch": b, "workflow": "u.yml", "event": "push", "sha": f"s{i}",
                         "date": day, "key": f"N\\{k}::t", "kind": "test", "section": "failure", "excerpt": "Idle timeout reached",
                         "component": None, "sig": sig} for i, (k, b, day) in enumerate(failures, 1)]
                write(f"flaky-scan/{d}/runs.jsonl", "".join(json.dumps({k: r[k] for k in (
                    "run_id", "branch", "workflow", "event", "sha", "date")}) + "\n" for r in rows))
                write_failures(argparse.Namespace(dir=os.path.join(here, d)), rows)
            subprocess.run(["git", "init", "-q", "--bare", "-b", "main", bare], check=True)
            subprocess.run(["git", "clone", "-q", bare, a], capture_output=True, check=True)
            for k, v in (("user.name", "t"), ("user.email", "t@example.org"), ("commit.gpgsign", "false")):
                git(a, "config", k, v)
            prop = {"status": "fix-proposed"}
            state("one", {"repo": "o/r", "out_of_scope_branches": ["5.4"]}, {
                "A": {**prop, "board": "fix-1", "notes": "kept"}, "B": {"status": "triaged", "board": "fix-1", "notes": "covered by fix-1"},
                "C": {**prop, "cause": "c2"}, "D": {**prop, "cause": "c2", "notes": "test part: fix-2-82"},
                "E": {**prop, "board": "fix-3"},
                "F": {**prop, "board": "fix-4", "regressed_runs": [9], "fixed_by": {"pr": 5, "commits": {"6.4": "aaaaaaaaaaa"}}},
                "G": {"status": "triaged", "board": "fix-4"}, "H": {"status": "triaged", "board": "fix-4"},
                "I": {**prop, "board": "fix-5"}, "J": {**prop, "cause": "c6"},
                "K": {**prop, "cause": "c7", "notes": "test part: fix-7-82"}, "L": {**prop, "board": "fix-2-82"}, "M": {**prop, "board": "fix-8"},
                "O": {"status": "fixed", "cause": "c2"}},  # as recorded before fixed_by, or by hand: nothing to say
                {"c1": {"board": "fix-1"}, "c2": {"board": "fix-2"}, "c6": {"board": "fix-6"}, "c7": {"board": "fix-7"}},
                [("A", "7.4", "2026-12-10"), ("F", "7.4", "2026-12-01"), ("G", "7.4", "2026-12-20"), ("H", "5.4", "2026-12-20")])
            state("two", {"repo": "O/R", "inherit_decisions_from": "one"}, {"A": {**prop, "cause": "c1"}, "H": {"status": "wontfix"}}, {}, [
                ("F", "7.4", "2026-12-13"), ("H", "7.4", "2026-12-20")])
            state("other", {"repo": "x/y"}, {"A": {**prop, "board": "fix-1"}, "M": {**prop, "board": "fix-8"}}, {}, [])
            jdump(os.path.join(here, "pull-requests.json"), {
                "fix-1": "o/r#11", "fix-2": "o/r#12", "fix-2-82": "o/r#15", "fix-3": "o/r#13", "fix-4": "o/r#14",
                "fix-5": "https://gitlab.example.org/o/r/-/merge_requests/77", "fix-6": "o/r#99"})
            write("log/FIXES.md", "# Log\n\n| Id | Notes |\n|---|---|\n| fix-10 | x |\n| fix-2-82 | y |\n| fix-2 | y |\n| fix-0 | z |\n\nend\n")
            git(a, "add", "-A")
            git(a, "commit", "-qm", "x")
            git(a, "push", "-q", "origin", "HEAD:main")
            git(a, "fetch", "-q")

            every = ["fix-0", "fix-1", "fix-2", "fix-2-82", "fix-3"]
            c["--list: open entries, two records of one cause, no log row"] = run(*every, list=True) == ("not closed: 4 of 5", [
                "fix-1: entries fix-proposed: 3, no fix-log row",
                "fix-2: entries to attribute to fix-2 or fix-2-82 (--also): 2",
                "fix-2-82: entries fix-proposed: 1, entries to attribute to fix-2 or fix-2-82 (--also): 2",
                "fix-3: entries fix-proposed: 1, no fix-log row"])
            write("mine.txt", "m\n")
            hook = os.path.join(a, ".git", "hooks", "pre-push")  # another session edits the same file just before the push
            write(".git/hooks/pre-push", f"#!/bin/sh\nrm \"$0\"\nunset $(git rev-parse --local-env-vars)\ngit clone -q '{bare}' '{fx}/b' && "
                  f"cd '{fx}/b' && sed -i 's/covered by fix-1/covered, edited/' flaky-scan/one/manual.json && "
                  "git -c user.name=b -c user.email=b@example.org commit -qam other && git push -q origin main\n")
            os.chmod(hook, 0o755)
            line, notes = run("fix-1", log="| fix-1 | merged |", log_file="log/FIXES.md")
            c["closed: own board, cause, the directory that inherits"] = (line, entry("one", "A"), entry("two", "A")) == (
                "closed: fix-1 (o/r#11, entries: 2)", {"status": "fixed", "board": "fix-1", "notes": "kept", "fixed_by": fixed(11)},
                {"status": "fixed", "cause": "c1", "fixed_by": fixed(11)})
            c["another status and another repository: left and named"] = (sorted(notes), entry("one", "B")["status"], entry(
                "other", "A")["status"]) == ([f"left open, other scans x/y, not o/r: {ids['A']}", f"left open, triaged: one {ids['B']}"],
                                             "triaged", "fix-proposed")
            c["another session's edit of the same file is kept"] = entry("one", "B")["notes"] == "covered, edited"
            c["one commit, no pull request in its message; the checkout's own file left"] = (
                git(bare, "log", "-1", "--format=%B|%G?", "main"), git(bare, "show", "--name-only", "--format=", "main").split(),
                git(a, "status", "--porcelain")) == ("[A] fix-1 closed\n|N", ["flaky-scan/one/manual.json", "flaky-scan/two/manual.json",
                                                                             "log/FIXES.md"], "?? mine.txt")
            c["log row in id order"] = [x for x in LOG_ROW.findall(show("log/FIXES.md"))] == ["fix-10", "fix-2-82", "fix-2", "fix-1", "fix-0"]
            tip = git(bare, "rev-parse", "main")
            c["closing again changes nothing"] = run("fix-1", log="| fix-1 | again |", log_file="log/FIXES.md")[0].startswith(
                "nothing to close") and git(bare, "rev-parse", "main") == tip
            line, notes = run("fix-2")
            c["two records of one cause: nothing guessed"] = (line, notes, git(bare, "rev-parse", "main")) == (
                "not closed: fix-2 (o/r#12, entries: 0)", [f"left open, fix-2 or fix-2-82? (--also): one {ids[k]}" for k in "CD"], tip)
            c["--with, and an entry's note, name the other record too"] = run("fix-6", others=["fix-6-82"], pr="o/r#11")[1][0].endswith(
                f"fix-6 or fix-6-82? (--also): one {ids['J']}") and run("fix-7", list=True)[1] == [
                "fix-7: entries to attribute to fix-7 or fix-7-82 (--also): 1, no fix-log row"]
            c["an entry with its own record is closed though the fix has two"] = run("fix-2-82", pr="o/r#15")[0].endswith("entries: 1)") and (
                entry("one", "L")["fixed_by"] == fixed(15))
            run("fix-2", also="C::t")
            run("fix-2", also="D::t")
            c["fixed by the other pull request alone: said"] = run("fix-2-82")[1] == [
                f"fixed by #12 only (--also if it needed o/r#15 too): one {ids[k]}" for k in "CD"]
            run("fix-2-82", also="C::t")
            c["--also attributes them, an entry takes both commits"] = (entry("one", "C")["fixed_by"], entry("one", "D")["fixed_by"]) == (
                fixed(12, {"7.4": "ccccccccccc", "8.2": "fffffffffff"}), fixed(12)) and run(*every[2:4], list=True)[0] == "not closed: 0 of 2"
            r = run("fix-2-82", also="C::t", fixed_by=16, merged_at="2026-12-12", fix_commit=["7.4=" + "d" * 40])
            c["a second commit for one branch is refused, the same request's is not"] = "already has the fix" in r[1][0] and run(
                "fix-2", also="C::t", fixed_by=12, merged_at="2026-12-10", fix_commit=["7.4=" + "d" * 40])[0].startswith("nothing to close")
            c["not merged: refused, --pr names the replacement"] = "not merged" in run("fix-3")[1][0] and run("fix-3", pr="o/r#14")[
                0].startswith("closed: fix-3 (o/r#14") and entry("one", "E")["fixed_by"] == fixed(14)
            r = run("fix-4", also="[GH]::t")
            c["--also refuses what failed after the merge, out-of-scope branches apart"] = (
                r[0] == "exit" and ids["G"] in r[1][0] and ids["H"] not in r[1][0] and entry("one", "F")["status"] == "fix-proposed")
            line, notes = run("fix-4", also="H::t")
            c["a reopened entry takes the new fix only; a late failure of an inherited copy is named"] = (
                entry("one", "F"), f"failed after the merge, last on 2026-12-13: two {ids['F']}" in notes, entry("one", "H")["status"]) == (
                {"status": "fixed", "board": "fix-4", "fixed_by": fixed(14)}, True, "fixed")
            r = run("fix-5")
            run("fix-5", fixed_by=3649, merged_at="2026-12-11T00:00:00Z", fix_commit=["main=" + "b" * 40], log="# New\n\n| Id |\n|---|\n| fix-5 |",
                log_file="new/FIXES.md")
            c["GitLab: the issue number is required, never the merge request's"] = "issue number" in r[1][0] and entry("one", "I")[
                "fixed_by"] == {"pr": 3649, "merged_at": "2026-12-11T00:00:00Z", "commits": {"main": "b" * 11}}
            c["a fix log that does not exist is created"] = show("new/FIXES.md") == "# New\n\n| Id |\n|---|\n| fix-5 |"
            tip = git(bare, "rev-parse", "main")
            bad = [("cannot be read", run("fix-6")), ("has no fix-7", run("fix-7")), ("no board record", run("x")),
                   ("goes with one id", run("fix-1", "fix-2", also="x")), ("go together", run("fix-1", log="| fix-1 |")),
                   ("no table row", run("fix-6", log="| fix-9 |", log_file="a.md")), ("private text", run(
                       "fix-6", log="| fix-6 | trig_abcdefghijkl |", log_file="a.md")), ("path from", run("fix-6", log="| fix-6 |", log_file="../a.md")),
                   ("BRANCH=SHA", run("fix-6", fixed_by=1, merged_at="2026-12-01", fix_commit=["x"])), ("no other entry", run("fix-1", also="zz")),
                   ("ISO 8601", run("fix-6", fixed_by=1, merged_at="yesterday")), ("no regex", run("fix-3", also="[")),
                   ("go together", run("fix-6", fixed_by=1)), ("--pr says which", run("fix-8", fixed_by=1, merged_at="2026-12-01")),
                   ("whole text of a new file", run("fix-1", log="| fix-1 |", log_file="lgo/FIXES.md"))]
            c["refused, nothing written"] = [w for w, r in bad if r[0] != "exit" or w not in r[1][0]] == [] and git(bare, "rev-parse", "main") == tip
            pulls[99] = ("7.4", "2026-12-10")
            c["release, fix-states"] = selftest_release(a, here, bare, git, ids) == []
            c["several ids, one commit"] = run("fix-6", "fix-4")[0] == "closed: fix-6 (o/r#99, entries: 1), fix-4 (o/r#14, entries: 0)" and git(
                bare, "log", "-1", "--format=%s", "main") == "[A] fix-6, fix-4 closed"
    finally:
        globals()["gh"] = real_gh
        os.environ.clear()
        os.environ.update(old)
        REPO = repo
        apply_parser_config(cfg)
    return c


def selftest_release(a, here, bare, git, ids):
    """`release` and `fix-states` in selftest_close's repository, before its last check: [failed check]. Adds directories `rel`
    and `heir`, which takes its decisions, and removes them."""
    c, e = {}, {k: ids[k] for k in "ABCDEFG"}

    def show(path):
        return json.loads(git(bare, "show", f"main:flaky-scan/{path}"))

    def said(f, **kw):
        try:
            return f(argparse.Namespace(**kw), here)
        except SystemExit as ex:
            return "exit", [str(ex)]

    def rel(i, **kw):
        return said(release, **{"id": i, "why": "no  repro\nfound", "branch": None, "log": None, "log_file": None, **kw})
    for d, scan, manual, causes in (
            ("rel", {"repo": "p/q"}, {
                e["A"]: {"status": "fix-proposed", "cause": "leak", "board": "zz-1", "notes": "kept"},
                e["B"]: {"status": "triaged", "cause": "leak"}, e["C"]: {"status": "fixed", "cause": "leak", "board": "zz-1"},
                e["D"]: {"status": "fix-proposed", "board": "zz-1"}, e["E"]: {"status": "wontfix", "board": "zz-1"},
                e["F"]: {"status": "triaged", "cause": "leak", "board": "zz-1-82"}, e["G"]: {"status": "triaged", "board": "zz-2"},
                ids["H"]: {"status": "triaged", "board": "zz-9"}},
                {"leak": {"title": "t", "mechanism": "m", "board": "zz-1", "evidence": ["seen"]}, "other": {"board": "zz-2"}}),
            ("heir", {"repo": "p/q", "inherit_decisions_from": "rel"}, {e["A"]: {"status": "triaged", "cause": "leak"}}, {})):
        for n, x in (("scan", scan), ("manual", manual), ("causes", causes)):
            jdump(os.path.join(here, d, f"{n}.json"), x)
    git(a, "add", "flaky-scan")
    git(a, "commit", "-qm", "rel")
    git(a, "push", "-q", "origin", "HEAD:main")
    line, notes = rel("zz-1", branch="me:fix-x")
    man, cs, heir = show("rel/manual.json"), show("rel/causes.json"), show("heir/manual.json")
    text = r"\d{4}-\d\d-\d\d: earlier attempt zz-1 \(branch me:fix-x\), released: no repro found"
    c["released"] = line == "released: zz-1 (causes: 1, entries: 4)"
    c["the cause: record off, evidence added"] = cs["leak"]["board"] == "" and cs["leak"]["evidence"][0] == "seen" and bool(
        re.fullmatch(text, cs["leak"]["evidence"][1])) and cs["other"] == {"board": "zz-2"}
    c["open entries: record off, triaged, notes kept"] = ["board" in man[e[k]] for k in "ABD"] == [False] * 3 and {
        man[e[k]]["status"] for k in "ABD"} == {"triaged"} and bool(re.fullmatch("kept\n" + text, man[e["A"]]["notes"]))
    c["closed entries and other records untouched"] = [man[e[k]] for k in "CEFG"] == [
        {"status": "fixed", "cause": "leak", "board": "zz-1"}, {"status": "wontfix", "board": "zz-1"},
        {"status": "triaged", "cause": "leak", "board": "zz-1-82"}, {"status": "triaged", "board": "zz-2"}]
    c["a directory that inherits the cause"] = bool(re.fullmatch(text, heir[e["A"]]["notes"]))
    c["said: no cause, another record"] = notes == [f"no cause, so no card in To fix (annotate --cause): rel {e['D']}",
                                                    f"still held by zz-1-82: rel {e['F']}"]
    c["one commit"] = git(bare, "log", "-1", "--format=%s", "main") == "[A] zz-1 released"
    c["claim refused while another record holds a member"] = claim(argparse.Namespace(
        dir=os.path.join(here, "rel"), what="leak", board="zz-3"))[0] == CLAIM_TAKEN
    rel("zz-1-82")
    c["then claimed again"] = claim(argparse.Namespace(dir=os.path.join(here, "rel"), what="leak", board="zz-3")) == (0, "claimed: leak is zz-3")
    tip = git(bare, "rev-parse", "main")
    c["releasing again changes nothing"] = rel("zz-1")[0].startswith("nothing to release") and git(bare, "rev-parse", "main") == tip
    c["refused"] = [w for w, r in (("no board record", rel("leak")), ("--why", rel("zz-2", why=" ")), ("private text", rel(
        "zz-2", why="trig_abcdefghijkl")), ("go together", rel("zz-2", log="| zz-2 |"))) if r[0] != "exit" or w not in r[1][0]] == []

    def states(x):
        path = os.path.join(os.path.dirname(bare), "records.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write(x)
        return said(write_fix_states, records=path)
    board = {**{i: "merged" for i in show("pull-requests.json")}, "zz-1": "dropped", "zz-3": "already-open", "zz-9": "dropped"}
    lines = "\n".join(["a notice", *(json.dumps({"id": i, "data": {"stage": x, "note": "n"}}) for i, x in board.items())])
    c["states written, coarse, every record"] = states(lines) == (
        f"fix-states: {len(board)} records written", ["ended (dropped), entries still open: zz-9 (1)"]) and show("fix-states.json")[
        "states"] == dict(sorted(board.items()))
    c["a stage before the pull request is wip"] = states(json.dumps({**board, "zz-3": "green"}))[0].endswith("written") and show(
        "fix-states.json")["states"]["zz-3"] == "wip"
    states(json.dumps(board))
    tip = git(bare, "rev-parse", "main")
    c["same states, same day: no commit"] = states(json.dumps(board))[0] == "fix-states: up to date" and git(bare, "rev-parse", "main") == tip
    c["states refused"] = [w for w, r in (
        ("zz-1 missing", states(json.dumps({k: v for k, v in board.items() if k != "zz-1"}))), ("zz-1 (lost)", states(json.dumps(
            {**board, "zz-1": "lost"}))), ("no board record", states("nothing"))) if r[0] != "exit" or w not in r[1][0]] == []
    git(a, "rm", "-rq", "flaky-scan/rel", "flaky-scan/heir", "flaky-scan/fix-states.json")
    git(a, "commit", "-qm", "rel gone")
    git(a, "push", "-q", "origin", "HEAD:main")
    bad = [k for k, ok in c.items() if not ok]
    if bad:
        print(f"FAIL release: {bad}", file=sys.stderr)
    return bad


def selftest_subject_kind():
    """Cases of a subject that is not Class::method outside a deprecation or notice section, stored with kind
    `deprecation` before 2026-12-15: the kind it is read with, and its class: {check: passed}."""
    import contextlib
    import io
    c = {}
    eq = "Failed asserting that string matches format description."
    rows = [("src/X/send.phpt", "failure", eq), ("N/XTest", "error", "Failed to remove directory /tmp/XTest"),
            ("src/X/Store.php:40", "error", "mkdir(): File exists"),
            ("vendor/l/Old.php:12", "warning", "Declaration of Old::run() should either be compatible with Base::run(): void"),
            ("vendor/l/New.php:3", "deprecation", "Method x() is deprecated")]
    as_test, as_deprecation = {k for k, _, _ in rows[:3]}, {k for k, _, _ in rows[3:]}
    with tempfile.TemporaryDirectory() as sd, contextlib.redirect_stderr(io.StringIO()):
        ns = argparse.Namespace(dir=sd, repo=None)
        jdump(os.path.join(sd, "scan.json"), {})
        jdump(os.path.join(sd, "manual.json"), {})
        recs = [{"run_id": i, "job_id": i * 10, "job": "Unit", "branch": "main", "workflow": "u.yml", "event": "push",
                 "sha": f"s{i}", "date": f"2026-11-0{i}", "key": k, "kind": "deprecation", "section": s, "excerpt": x,
                 "component": "src/X"} for i, (k, s, x) in enumerate(rows, 1)]
        with open(os.path.join(sd, "runs.jsonl"), "w", encoding="utf-8") as f:
            f.writelines(json.dumps({k: r[k] for k in ("run_id",) + RUN_FIELDS if k in r}) + "\n" for r in recs)
        write_failures(ns, [dict(r, sig=sig_of("deprecation", r["excerpt"])) for r in recs])
        kinds = {r["key"]: r["kind"] for r in load_failures(ns)}
        c["read: a stored .phpt, test class or PHP warning at file:line of kind deprecation is read as test"] = all(
            kinds.get(k) == "test" for k in as_test)
        c["read: deprecation wording or section keeps kind deprecation"] = all(
            kinds.get(k) == "deprecation" for k in as_deprecation)
        c["id: key#sig unchanged"] = sig_of("test", eq) == sig_of("deprecation", eq)
        cmd_classify(ns)
        bl = jload(os.path.join(sd, "out", "backlog.json"))
        reasons = {e["key"]: e.get("reason") for e in bl.values()}
        c["classify: reason deprecation only on the deprecation ones"] = (
            {k for k, r in reasons.items() if r == "deprecation"} == as_deprecation)
    return c


def selftest_suggested():
    """Cases of the suggested verdicts (rules T and D, accept-suggested) on a synthetic state dir and git clone:
    {case group: {check: passed}}."""
    import contextlib
    import io
    out = {g: {} for g in ("suggest_scope", "suggest_t", "suggest_d", "suggest_fields", "accept_suggested",
                           "suggest_both")}
    d = out["suggest_d"]
    family = {
        "class, interface, trait or enum not found": ('Interface "App\\Contract" not found', 'Trait "App\\T" not found'),
        "undefined function, method or constant": ("Call to undefined method App\\Foo::bar()",
                                                   "Undefined constant App\\Foo::BAR"),
        "unknown named parameter or too few arguments": ("Unknown named parameter $limit",
                                                         "Too few arguments to function App\\Foo::__construct(), 1 passed"),
        "type error": ("TypeError: App\\Foo::bar(): Argument #1 ($id) must be of type int, string given",),
        "invalid enum value": ('"draft" is not a valid backing value for enum App\\Status',),
        "missing table or column": ("SQLSTATE[42S02]: Base table or view not found: 1146 Table 'db.t' doesn't exist",
                                    "SQLSTATE[42S22]: Column not found: 1054 Unknown column 'x'"),
        "PHP or SQL syntax error": ('syntax error, unexpected token "}"', "SQLSTATE[42000]: Syntax error or access "
                                    "violation: 1064 You have an error in your SQL syntax"),
    }
    for label, texts in family.items():
        for t in texts:
            got = suggest_d([{"excerpt": t}], SUGGEST_REAL_PATTERNS)
            d[f"{label}: {t[:40]}"] = bool(got) and label in got["evidence"]
    for t in ("Failed asserting that false is true.", 'Failed asserting that 3 is not of expected type "string".',
              "Expected status code 200 but received 500.", "TypeError: Cannot read properties of undefined (reading 'x')"):
        d[f"no D: {t[:40]}"] = suggest_d([{"excerpt": t}], SUGGEST_REAL_PATTERNS) is None
    d["every failure must match"] = suggest_d([{"excerpt": "Undefined constant X"}, {"excerpt": "Failed asserting"}],
                                              SUGGEST_REAL_PATTERNS) is None

    eng, eq = "Call to undefined function App\\helper()", "Failed asserting that two strings are equal."
    http500 = "Expected status code 200 but received 500. Error: Undefined constant App\\Foo::BAR"

    def rec(rid, job, key, branch, sha, excerpt, base=None, kind="test"):
        r = {"run_id": rid, "job_id": job, "job": "Unit", "branch": branch, "workflow": "u.yml",
             "event": "pull_request" if base else "push", "sha": sha, "date": f"2026-11-0{rid % 9 + 1}", "key": key,
             "kind": kind, "section": "failure", "excerpt": excerpt, "component": "src/X"}
        return dict(r, base=base) if base else r

    with tempfile.TemporaryDirectory() as fx, contextlib.redirect_stderr(io.StringIO()) as err:
        repo = os.path.join(fx, "clone")

        def git_(*argv):
            return subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                                   "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *argv],
                                  check=True, capture_output=True, text=True).stdout.strip()

        def commit(branch, start, files):
            if start:
                git_("checkout", "-q", "-B", branch, start)
            for f_, body in files.items():
                os.makedirs(os.path.dirname(os.path.join(repo, f_)), exist_ok=True)
                with open(os.path.join(repo, f_), "w", encoding="utf-8") as f:
                    f.write(body)
            git_("add", "-A")
            git_("commit", "-q", "-m", branch)
            return git_("rev-parse", "HEAD")[:10]
        os.makedirs(repo)
        subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True)
        base = commit("main", None, {f"src/{n}.php": n for n in ("A", "B", "C", "P", "Q", "x")})
        c1 = commit("feat", base, {"src/A.php": "a1", "src/B.php": "b1"})
        c1b = commit("feat", c1, {"src/z.php": "z"})
        c2 = commit("feat2", base, {"src/x.php": "x2"})
        c3 = commit("feat2", c2, {"src/C.php": "c3"})
        c4 = commit("other", base, {"src/y.php": "y"})
        c5 = commit("featp", base, {"src/P.php": "p5"})
        commit("proj", base, {"src/Q.php": "q1"})
        c6 = commit("step", "proj", {"src/s.php": "s"})
        sd = os.path.join(fx, "state")
        os.makedirs(sd)
        recs = [rec(1, 11, "A::t", "o:feat", c1, eng, "main"), rec(1, 12, "B::t", "o:feat", c1, eq, "main"),
                rec(2, 21, "C::t", "o:feat2", c2, eq, "main"), rec(3, 31, "C::t", "o:feat2", c3, eq, "main"),
                rec(5, 51, "P::t", "feature/p", c5, eq), rec(7, 71, "Q::t", "o:step", c6, eq, "proj"),
                rec(41, 411, "S1::t", "o:s1", "41", eng), rec(42, 421, "S2::t", "o:s2", "42", eng),
                rec(43, 431, "S3::t", "o:s3", "43", eng), rec(44, 441, "FATAL x", "o:s4", "44", eng, kind="fatal"),
                rec(45, 451, "S5::t", "main", "45", eng), rec(46, 461, "S6::t", "o:s6a", "46", eng),
                rec(47, 471, "S6::t", "o:s6b", "47", eng), rec(48, 481, "X::t", "o:x", "48", "Widget registry mismatch"),
                rec(52, 521, "H::t", "o:h", "52", http500),
                rec(53, 531, "H2::t", "o:h2", "53", "Expected status code 200 but received 500.")]

        def write(rows):
            with open(os.path.join(sd, "failures.jsonl"), "w", encoding="utf-8") as f:
                f.writelines(json.dumps(r) + "\n" for r in rows)
        write(recs)
        scan_ = {"suggest_real_patterns": [["Widget registry mismatch", "widget registry mismatch"]]}
        jdump(os.path.join(sd, "scan.json"), scan_)
        sid = lambda key, ex: f"{key}#{sig_of('test', ex)}"
        jdump(os.path.join(sd, "manual.json"), {sid("S2::t", eng): {"status": "triaged"},
                                                 sid("S3::t", eng): {"classification_override": "flaky"}})
        ns, nr = argparse.Namespace(dir=sd, repo=None), argparse.Namespace(dir=sd, repo=repo)

        def bl():
            return jload(os.path.join(sd, "out", "backlog.json"))

        def rules(key):
            e = next(e for e in bl().values() if e["key"] == key)
            return [s["rule"] for s in e.get("suggested") or []]

        def man(key):
            return next((v for k, v in (jload(os.path.join(sd, "manual.json"), {}) or {}).items()
                         if k.split("#")[0] == key), {})
        cmd_classify(ns)
        sc = out["suggest_scope"]
        sc["status new, class unknown, kind test, one feature branch: D"] = rules("S1::t") == ["D"]
        sc["status triaged: none"] = rules("S2::t") == []
        sc["class flaky (override): none"] = rules("S3::t") == []
        fatal = next(e for e in bl().values() if e["key"] == "FATAL x")
        sc["kind fatal, class unknown: none"] = rules("FATAL x") == [] and fatal["classification"] == "unknown"
        sc["a maintained branch: none"] = rules("S5::t") == []
        sc["two branches: none"] = rules("S6::t") == []
        d["scan.json suggest_real_patterns"] = (rules("X::t") == ["D"]
                                                and "widget registry mismatch" in bl()[sid("X::t", "Widget registry mismatch")]["suggested"][0]["evidence"])
        d["HTTP 500 with an engine exception: D"] = rules("H::t") == ["D"]
        d["HTTP 500 alone: no D"] = rules("H2::t") == []
        t = out["suggest_t"]
        t["no clone: no T"] = rules("A::t") == ["D"] and rules("B::t") == [] and "suggested" not in man("A::t")
        cmd_classify(nr)
        t["every failure changes the file: T"] = rules("A::t") == ["T", "D"] and rules("B::t") == ["T"]
        t["a failure whose diff lacks the file: no T"] = rules("C::t") == []
        t["no PR base, no base_branch: no T"] = rules("P::t") == []
        t["no base_branch: the PR's base, a step that leaves the file alone: no T"] = rules("Q::t") == []
        st = man("A::t").get("suggested") or {}
        t["manual.json keeps rule, evidence (file, sha, merge-base), verified commits"] = (
            st.get("rule") == "T" and st.get("verified") == [c1]
            and all(x in st.get("evidence", "") for x in ("src/A.php", c1, f"merge-base {base}", "with main")))
        jdump(os.path.join(sd, "scan.json"), dict(scan_, base_branch="main"))
        cmd_classify(nr)
        t["scan.json base_branch stands in for a missing PR base"] = rules("P::t") == ["T"]
        t["base_branch before the PR's base: the project's change counts"] = rules("Q::t") == ["T"]
        cmd_classify(ns)
        t["kept without --repo"] = rules("A::t") == ["T", "D"] and rules("B::t") == ["T"] and rules("P::t") == ["T"]
        mj = jload(os.path.join(sd, "manual.json"))
        mj[sid("A::t", eng)]["suggested"]["evidence"] = "kept"
        jdump(os.path.join(sd, "manual.json"), mj)
        cmd_classify(nr)
        t["verified commits are not checked again"] = bl()[sid("A::t", eng)]["suggested"][0]["evidence"] == "kept"
        write(recs + [rec(6, 61, "A::t", "o:feat", c1b, eng, "main")])
        cmd_classify(ns)
        t["a new commit, no clone: T hidden, kept in manual.json"] = (
            rules("A::t") == ["D"] and (man("A::t").get("suggested") or {}).get("evidence") == "kept")
        cmd_classify(nr)
        st = man("A::t").get("suggested") or {}
        t["a new commit with a clone: checked again"] = (rules("A::t") == ["T", "D"] and st.get("verified") == sorted([c1, c1b])
                                                         and st.get("evidence") != "kept")
        recs += [rec(6, 61, "A::t", "o:feat", c1b, eng, "main"), rec(8, 81, "P::t", "feature/p", c4, eq)]
        write(recs)
        cmd_classify(nr)
        t["a new commit that lacks the file: T and its manual.json record gone"] = (
            rules("P::t") == [] and "suggested" not in man("P::t"))

        # a merged branch, and a PR against another maintained branch than base_branch
        def merge(into, what):
            git_("checkout", "-q", into)
            git_("merge", "-q", "--no-ff", "-m", f"merge {what}", what)
            return git_("rev-parse", "HEAD")[:10]

        def t_of(key, sha, base_, base_branch=""):
            return suggest_t({"key": key, "occurrences": [{"sha": sha, "base": base_}]}, Git(repo), base_branch,
                             re.compile(r"^(main|1\.x)$")) or {}
        m1 = merge("main", c1b)
        commit("main", None, {"src/later.php": "l"})
        x1 = commit("1.x", base, {"src/A.php": "from 1.x"})
        x2 = commit("fix1x", x1, {"src/B.php": "fix"})
        ev = t_of("A::t", c1, "main").get("evidence", "")
        t["a merged branch: compared with the base before its merge"] = f"merge-base {base} with main before its merge {m1}" in ev
        t["a merged branch that leaves the file alone: no T"] = t_of("C::t", c1, "main") == {}
        git_("checkout", "-q", "main")
        direct = commit("main", None, {"src/A.php": "pushed"})
        commit("main", None, {"src/later.php": "l2"})
        t["a commit pushed to the base itself: no T"] = t_of("A::t", direct, "main") == {}
        t["a PR against a maintained branch: that branch, not base_branch"] = (
            "with 1.x" in t_of("B::t", x2, "1.x", "main").get("evidence", "") and t_of("A::t", x2, "1.x", "main") == {})
        merge("1.x", x2)
        t["the same once merged"] = "with 1.x before its merge" in t_of("B::t", x2, "1.x", "main").get("evidence", "")

        f_ = out["suggest_fields"]
        cmd_candidates(argparse.Namespace(dir=sd, repo=None, kb=None))
        cands = jload(os.path.join(sd, "out", "candidates", "candidates.json"))
        ra = next(r for r in cands if r["test"] == "A::t")
        f_["candidates.json: suggested, T then D"] = [s["rule"] for s in ra.get("suggested") or []] == ["T", "D"]
        f_["candidates.json: no field without a suggestion"] = "suggested" not in next(r for r in cands if r["test"] == "C::t")
        text = open(os.path.join(sd, "out", "candidates", ra["file"]), encoding="utf-8").read()
        f_["candidate file: a suggested verdict line per rule, with evidence and the confirm command"] = (
            "| suggested verdict | real, rule T: src/A.php changed" in text and "| suggested verdict | real, rule D: engine" in text
            and "--accept-suggested T --owner <you>" in text)
        f_["the entry stays in todo/unknown"] = ra["group"] == ["todo", "unknown"]

        def an(**kw):
            return argparse.Namespace(**{**dict(dir=sd, match=None, match_flag=None, status=None, owner=None,
                                                override=None, notes=None, append_notes=None, board=None, fixed_by=None,
                                                merged_at=None, fix_commit=None, all_sigs=False, cause=None,
                                                accept_suggested=None), **kw})
        a = out["accept_suggested"]
        before = jload(os.path.join(sd, "manual.json"))
        for k, ns_ in (("no --owner: refused", an(accept_suggested="T")),
                       ("with --status: refused", an(accept_suggested="T", owner="me", status="triaged"))):
            try:
                cmd_annotate(ns_)
                a[k] = False
            except SystemExit:
                a[k] = jload(os.path.join(sd, "manual.json")) == before
        err.seek(0)
        err.truncate(0)
        hits = cmd_annotate(an(accept_suggested="T", owner="me", match_flag="^B::"))
        a["--match narrows, count printed"] = hits == [sid("B::t", eq)] and "accept-suggested T: 1 entries" in err.getvalue()
        mb_ = man("B::t")
        a["status not-flaky, override real, owner"] = (mb_.get("status"), mb_.get("classification_override"),
                                                       mb_.get("owner")) == ("not-flaky", "real", "me")
        a["dated note naming rule, confirmer and evidence"] = bool(re.fullmatch(
            r"\d{4}-\d\d-\d\d: rule T suggested, confirmed by me: src/B\.php changed by every failing commit .*",
            mb_.get("notes") or ""))
        after = jload(os.path.join(sd, "manual.json"))
        a["entries not accepted are untouched"] = {k: v for k, v in after.items() if not k.startswith("B::")} == {
            k: v for k, v in before.items() if not k.startswith("B::")}
        a["the accepted entry leaves the suggestions"] = rules("B::t") == [] and "suggested" not in mb_
        b = out["suggest_both"]
        b["an entry with T and D shows both"] = rules("A::t") == ["T", "D"]
        hits = cmd_annotate(an(accept_suggested="D", owner="me", match_flag="^A::"))
        ma = man("A::t")
        b["confirming D alone closes it, the note names D"] = (
            hits == [sid("A::t", eng)] and ma.get("status") == "not-flaky"
            and "rule D suggested, confirmed by me: engine error" in ma.get("notes", "") and "rule T" not in ma.get("notes", ""))
        b["it no longer counts for T"] = cmd_annotate(an(accept_suggested="T", owner="me", match_flag="^A::")) == []
        a["every open entry carrying D"] = sorted(cmd_annotate(an(accept_suggested="D", owner="me"))) == sorted(
            [sid("S1::t", eng), sid("X::t", "Widget registry mismatch"), sid("H::t", http500)])
    return out


# ---------------------------------------------------------------- main
def load_repo_config(args):
    """scan.json "repo" and "parser" of this state directory; absent = symfony/symfony."""
    global REPO
    scan = jload(p(args, "scan.json"), {}) or {}
    REPO = scan.get("repo", DEFAULT_REPO)
    gitlab = scan.get("gitlab") or {}
    if gitlab and (not re.fullmatch(r"[\w-]+(\.[\w-]+)+", str(gitlab.get("host"))) or set(gitlab) - {"host", "forks", "delay"}
                   or "repo" not in scan):
        raise SystemExit(f"{p(args, 'scan.json')}: gitlab must be {{\"host\": \"<host name>\"}} (options: forks, delay), with "
                         "`repo` the project's path")
    GITLAB.clear()
    GITLAB.update(gitlab)
    apply_parser_config(scan.get("parser") or {})


def apply_parser_config(block):
    """Set CFG and rebuild the rule lists from their defaults (safe to call several times in one process)."""
    global INFRA
    SIG_RULES[:] = [(re.compile(rx), to) for rx, to in block.get("sig_rules") or []] + list(DEFAULT_SIG_RULES)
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
    drop = set(CFG.get("drop_flaky_patterns", []))
    if drop - {label for _, label in DEFAULT_FLAKY_PATTERNS}:
        raise SystemExit(f"scan.json parser: drop_flaky_patterns: unknown label(s) {sorted(drop - {l for _, l in DEFAULT_FLAKY_PATTERNS})}")
    FLAKY_PATTERNS[:] = [x for x in DEFAULT_FLAKY_PATTERNS if x[1] not in drop] + [tuple(x) for x in CFG.get("flaky_patterns", [])]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", help="state directory holding scan.json (e.g. flaky-scan/symfony); required except for selftest")
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("collect", help="fetch failed runs/jobs/logs with gh")
    c.add_argument("--since", required=True, help="YYYY-MM-DD (inclusive)")
    c.add_argument("--until", required=True, help="YYYY-MM-DD (inclusive)")
    c.add_argument("--workflows", nargs="+", help=f"default: scan.json workflows, else {' '.join(WORKFLOWS)}")
    c.add_argument("--events", nargs="+", help="default: scan.json events, else push")
    c.add_argument("--branches", nargs="*", default=[], help="only these branches (default: all)")
    c.add_argument("--refresh", action="store_true", help="re-download logs already cached")
    c.add_argument("--jobs", "--parallel", dest="jobs", type=int, default=4,
                   help="gh calls at a time (job lists and logs; default 4)")
    c.add_argument("--force", action="store_true", help="also re-process runs already in runs.jsonl")
    c.add_argument("--skip-branches", nargs="*", help="default: scan.json out_of_scope_branches")
    c.add_argument("--all-runs", action="store_true",
                   help="list every completed run, green ones included (no logs) -> allruns.jsonl")
    c.add_argument("--reruns", action="store_true",
                   help="runs green after a re-run: fetch the failed jobs of their earlier attempts")
    ex = sub.add_parser("extract", help="cache/logs -> <dir>/extracts/<job>.txt, committable (the failure output of "
                                        "each job and its surroundings)")
    ex.add_argument("--refresh", action="store_true", help="rewrite the extracts already there")

    i = sub.add_parser("ingest-mcp", help="load GitHub MCP JSON dumps into the cache")
    i.add_argument("files", nargs="+", help="files or globs")
    i.add_argument("--run-id", type=int, help="run id for single-job dumps")
    i.add_argument("--force", action="store_true", help="also re-ingest runs already in runs.jsonl")

    pa = sub.add_parser("parse")
    pa.add_argument("--repo", help="clone of the repository: completes test names cut by `artisan test`")
    pa.add_argument("--strict", action="store_true",
                    help="keep no record or runs.jsonl job id of a job whose full log is in the cache: applies a rule "
                         "that was removed or narrowed (what `rebuild-check --from-cache` reports)")
    pa.add_argument("--full", action="store_true", help="re-read every cached log (ignore the parse cache, cache/parse/)")
    cl = sub.add_parser("classify")
    cl.add_argument("--repo", help="upstream clone for fix checks (git merge-base --is-ancestor)")
    l = sub.add_parser("link", help="attach related issues/PRs via the search API")
    l.add_argument("--classes", nargs="+", default=list(LINK_CLASSES),
                   help="classes whose entries are searched (default: %(default)s)")
    l.add_argument("--refresh", action="store_true", help="also entries already searched (links or links_searched); "
                   "each term is searched again, not read from the search cache")
    l.add_argument("--quick", action="store_true", help="search only the method name")
    l.add_argument("--match", help="only entries whose key matches this regex")
    l.add_argument("--sleep", type=float, help=f"minimum seconds between two searches (default {SEARCH_FLOOR}; the "
                   "pace otherwise follows the x-ratelimit headers of the search API)")
    l.add_argument("--all-entries", action="store_true",
                   help="also entries that get no candidate file (scan.json candidate_min_branches)")
    l.add_argument("--dry-run", action="store_true", help="count the entries and search calls, search nothing")
    sub.add_parser("report")
    rs = sub.add_parser("resolve", help="find the failing test of UNATTRIBUTED jobs (annotations / full log)")
    rs.add_argument("--log-urls", help="JSON {job_id: logs_url} e.g. from MCP get_job_logs return_content=false")
    rs.add_argument("--jobs", nargs="*", type=int, help="extra job ids to resolve")
    rs.add_argument("--no-gh", action="store_true", help="do not call gh (annotations / logs endpoints)")
    rs.add_argument("--refetch", action="store_true",
                    help="download full logs and annotations again even when cache/ holds them (job meta \"full\": true, "
                         "cache/annotations/)")
    rs.add_argument("--parallel", type=int, default=4,
                    help="jobs resolved at a time (annotations and full logs; default 4; --jobs lists job ids)")
    rs.add_argument("--full-logs", action="store_true",
                    help="also fetch the full log when the tail or annotations named the failure: `all` can only "
                         "attribute a job to a test from a log in cache/")
    rs.add_argument("--skip-branches", nargs="*", help="default: scan.json out_of_scope_branches")
    a = sub.add_parser("annotate", help="set manual fields on one backlog entry")
    a.add_argument("match", nargs="?", help="regex selecting exactly one key")
    a.add_argument("--match", dest="match_flag", metavar="REGEX", help="the same regex, as an option")
    a.add_argument("--accept-suggested", choices=SUGGEST_RULES,
                   help="confirm a suggested verdict: every open entry carrying it (--match narrows them) takes status "
                        "not-flaky and a dated note; needs --owner")
    a.add_argument("--status", choices=STATUSES)
    a.add_argument("--owner")
    a.add_argument("--override", choices=["", "flaky", "real", "unknown", "infra", "state-leak"],
                   help="state-leak: a test fails from state another test or a helper left behind (set by a triage only)")
    a.add_argument("--notes", help="replace the notes")
    a.add_argument("--append-notes", help="add a line '<UTC date>: <text>' to the notes")
    a.add_argument("--board", help="board record, e.g. fix-12")
    a.add_argument("--fixed-by", help="upstream PR number that fixed it; '' removes the fix record (PR, merge "
                                      "date, commits); the status is left as it is")
    a.add_argument("--merged-at", help="merge date of that PR (ISO 8601)")
    a.add_argument("--fix-commit", action="append", metavar="BRANCH=SHA",
                   help="merge commit of the fix on a branch (repeatable)")
    a.add_argument("--all-sigs", action="store_true", help="apply to every entry the regex matches")
    a.add_argument("--cause", help="cause slug of causes.json (a flaky or state-leak verdict, or a triaged CI entry); "
                                   "'' removes it")
    ca = sub.add_parser("cause", help="create or edit a cause of causes.json (the cards of the Candidates site)")
    ca.add_argument("slug", help="lowercase letters, digits, hyphens; 40 characters at most")
    ca.add_argument("--title")
    ca.add_argument("--mechanism", help="one line: why the tests fail")
    ca.add_argument("--evidence", action="append", help="one evidence line (repeatable; replaces the list)")
    ca.add_argument("--fix-idea")
    ca.add_argument("--board", help="board record of the fix, e.g. fix-12 or ux-03 (set at Pick); '' removes it")
    ca.add_argument("--ticket", help="the ticket that meets the analysis's pre-fix gate (KNOWLEDGE.md \"This analysis\"); "
                                     "'' removes it")
    ca.add_argument("--actionable", choices=["yes", "no", ""],
                    help="verdict of a CI card: will the team fix the environment? Needs --by and --why; '' clears it")
    ca.add_argument("--by", help="who gave the --actionable verdict")
    ca.add_argument("--why", help="why, in one line")
    cm = sub.add_parser("claim", help="at Pick: set the board record of a cause or entry, commit it and push it to origin's "
                                      f"main; exit code {CLAIM_TAKEN} when another record holds it")
    cm.add_argument("what", help="cause slug, or entry: its id `key#sig` or a regex with a `#` that selects one")
    cm.add_argument("--board", required=True, help="the board record you reserved, e.g. fix-12")
    co = sub.add_parser("close", help="after the merge: mark a fix's entries fixed on origin's main, in every state directory "
                                      "(no --dir), with its fix-log row; --list names the records not closed")
    co.add_argument("ids", nargs="+", metavar="id", help="board record, e.g. fix-12 (several: no option but --with)")
    co.add_argument("--list", action="store_true", help="these records are final: print those not closed, and why; writes nothing")
    co.add_argument("--with", dest="others", nargs="+", metavar="ID", help="the fix's other records, one per pull request, when "
                                                                           "the repository does not name them yet")
    co.add_argument("--also", metavar="REGEX", help="also these entries of the record or of the fix's other records, whatever "
                                                    "their status; refused when one failed after the merge day")
    co.add_argument("--pr", metavar="OWNER/REPO#N", help="the merged pull request (default: pull-requests.json)")
    co.add_argument("--fixed-by", type=int, metavar="N", help="with --merged-at and --fix-commit, for a merge gh cannot read: "
                                                              "the pull request's number, on a GitLab the issue's")
    co.add_argument("--merged-at", help="merge date (ISO 8601)")
    co.add_argument("--fix-commit", action="append", metavar="BRANCH=SHA", help="merge commit on a branch (repeatable)")
    co.add_argument("--log-file", metavar="PATH", help="the fix log, from the repository's root (KNOWLEDGE.md key Fix log)")
    co.add_argument("--log", metavar="ROW", help="its new table row, `| <id> | ...`; the whole text of a file that does not exist")
    rl = sub.add_parser("release", help="a fix ended with nothing merged: take its board record off its causes and open entries on "
                                        "origin's main, so that another fixer can claim them (no --dir)")
    rl.add_argument("id", help="board record, e.g. fix-12")
    rl.add_argument("--why", required=True, help="one line for the next fixer: what was tried, why it ended")
    rl.add_argument("--branch", help="the fix branch kept, e.g. owner:fix-foo")
    rl.add_argument("--log-file", metavar="PATH", help="as for `close`")
    rl.add_argument("--log", metavar="ROW", help="as for `close`")
    fs = sub.add_parser("fix-states", help="write fix-states.json, the coarse state of every board record, on origin's main (no --dir)")
    fs.add_argument("records", help="saved answer of a query of all the board's records, or a JSON object {id: stage}")
    se = sub.add_parser("seen", help="run already classified? / error already seen? / already fixed?")
    se.add_argument("--run", type=int)
    se.add_argument("--job", type=int)
    se.add_argument("--excerpt", help="first error line; matched by signature")
    se.add_argument("--key", help="regex on the test key")
    se.add_argument("--occurrences", type=int, default=0, metavar="N",
                    help="also print the N latest occurrences of each hit: date, branch, sha, run, job")
    bf = sub.add_parser("backfill", help="fixed_by from 'fixed by #NNNN' notes (git log in an upstream clone)")
    bf.add_argument("--repo", required=True)
    bf.add_argument("--remote", default="origin")
    bf.add_argument("--branches", nargs="*", default=[], help="extra branches to search")
    bf.add_argument("--refresh", action="store_true")
    pp = sub.add_parser("pipe", help="print what waits for a triage in --dir as JSON")
    pp.add_argument("--all", action="store_true", help="no --dir: one JSON line per repository, the `pipe` field of its board document")
    cd = sub.add_parser("candidates", help="write candidates/*.md, candidates.json, others.json and groups.json")
    cd.add_argument("--kb", help="path to KNOWLEDGE.md (default: KNOWLEDGE.md next to flaky-scan/); targets/ and repro/ are read next to it")
    sr = sub.add_parser("scan-report", help="the totals of a SCAN-<date>.md against a commit, each with a second count")
    sr.add_argument("--base", default="HEAD", help="commit to compare with (default HEAD: before committing the scan)")
    sr.add_argument("--since", help="start of the runs API counts: failed runs by day, report_workflows (default scan.json since)")
    sr.add_argument("--no-gh", action="store_true", help="skip the runs API counts (gh calls)")
    rc = sub.add_parser("rebuild-check", help="rebuild backlog.json from the inputs alone in a temp dir; print differing ids")
    rc.add_argument("--from-cache", action="store_true",
                    help="also re-parse the cached job logs: print the failures.jsonl records and runs.jsonl rows "
                         "that today's parser no longer gives, or gives anew (run it after a parser or rule change)")
    st = sub.add_parser("selftest", help="parse selftest/*.log and compare with the expected records")
    st.add_argument("--update", action="store_true", help="rewrite selftest/*.expected.json")
    pg = sub.add_parser("pages", help="build the Candidates site (board/pages/ and its data) from the committed scans (no --dir)")
    pg.add_argument("--out", required=True, help="output directory, e.g. _site")
    sc = sub.add_parser("scan", help="the scan recipe: three collects, all, resolve --full-logs, all, link --quick, all")
    sc.add_argument("--until", required=True, help="YYYY-MM-DD (inclusive), the new end of the window")
    sc.add_argument("--since", help="YYYY-MM-DD: start of a first scan (default: scan.json until)")
    sc.add_argument("--overlap", type=int, default=14,
                    help="days before the previous until that --all-runs and --reruns list again (default 14: a re-run "
                         "keeps its run's creation date; the longest delay measured was 9.81 days)")
    sc.add_argument("--repo", help="clone of the repository, passed to every `all`")
    sc.add_argument("--kb", help="path to KNOWLEDGE.md")
    sc.add_argument("--jobs", type=int, default=4, help="gh calls at a time in collect and resolve (default 4)")
    sc.add_argument("--skip-branches", nargs="*", help="default: scan.json out_of_scope_branches")
    sc.add_argument("--extract", action="store_true", help="last: `extract` (writes <dir>/extracts/, to commit)")
    sc.add_argument("--archive-month", metavar="YYYY-MM",
                    help="last: archive the cached logs of the runs created that month into one .tar.xz (--archive-dir)")
    sc.add_argument("--archive-dir", help="directory of the archive, outside any git work tree")
    al = sub.add_parser("all", help="parse + classify + report + candidates")
    al.add_argument("--repo", help="upstream clone for fix checks and for cut test names")
    al.add_argument("--kb", help="path to KNOWLEDGE.md")
    al.add_argument("--full", action="store_true", help="parse: re-read every cached log (ignore cache/parse/)")

    for x in (ap, *sub.choices.values()):  # before or after the command
        x.add_argument("--quiet", action="store_true", default=False if x is ap else argparse.SUPPRESS,
                       help=f"no progress lines (stderr, every {PROGRESS_EVERY} s once a command has run that long); "
                            "results, warnings and rate-limit waits stay")

    args = ap.parse_args()
    if not args.quiet:
        progress_heartbeat()
    if args.cmd in ("scan-report", "rebuild-check"):
        RunStep(args.cmd).__enter__()  # to the end of the process
    if args.cmd == "selftest":
        return cmd_selftest(args)
    if args.cmd == "pages":
        return cmd_pages(args)
    if args.cmd == "pipe" and args.all:
        return cmd_pipe(args)
    if args.cmd == "close":
        return cmd_close(args)
    if args.cmd == "release":
        return cmd_release(args)
    if args.cmd == "fix-states":
        return cmd_fix_states(args)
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
        args.workflows = args.workflows or scan.get("workflows") or ([] if on_gitlab() else WORKFLOWS)
        args.events = args.events or scan.get("events") or (GITLAB_EVENTS if on_gitlab() else ["push"])
        scan.update({"since": min(filter(None, [scan.get("since"), args.since])),
                     "until": max(filter(None, [scan.get("until"), args.until])), "scanned_at": utc_now(),
                     **({} if on_gitlab() else {"workflows": sorted(set(scan.get("workflows", [])) | set(args.workflows))}),
                     "events": sorted(set(scan.get("events", [])) | set(args.events))})
        jdump(p(args, "scan.json"), scan)
    {"collect": cmd_collect, "ingest-mcp": cmd_ingest_mcp, "parse": cmd_parse, "classify": cmd_classify,
     "link": cmd_link, "report": cmd_report, "annotate": cmd_annotate, "resolve": cmd_resolve, "seen": cmd_seen,
     "backfill": cmd_backfill, "candidates": cmd_candidates, "pipe": cmd_pipe, "selftest": cmd_selftest, "all": cmd_all,
     "rebuild-check": cmd_rebuild_check, "cause": cmd_cause, "claim": cmd_claim,
     "extract": cmd_extract, "scan": cmd_scan, "scan-report": cmd_scan_report}[args.cmd](args)


if __name__ == "__main__":
    main()
