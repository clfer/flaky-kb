# flaky-scan — deterministic flaky-test backlog for symfony/symfony CI

`flaky_scan.py` (Python ≥ 3.9, standard library only) turns failed GitHub Actions
jobs into a ranked, annotated backlog. Every step reads and writes files in this
directory, so any agent (or a human) can pick up where the last one stopped.

```
collect / ingest-mcp ──► cache/{runs,jobs,logs}/       raw data (git-ignored, ~13 MB for 2 weeks); skips runs in runs.jsonl
parse [--strict] [--full] ──► failures.jsonl + runs.jsonl   one line per distinct failure with its error `sig` and its job ids, one line per job; one line per processed run; --strict drops what a cached full log no longer gives; only changed logs are read again (cache/parse/), --full reads them all
classify [--repo]    ──► out/backlog.json + manual.json    one entry per `key#sig` from failures.jsonl, + manual fields from manual.json; --repo checks fixes
link                 ──► manual.json + out/ links  related issues/PRs (search cached per repository in .cache/search/)
report               ──► out/BACKLOG.md                ranked table: flaky › unknown › real, by occurrences
candidates           ──► out/candidates/*.md + README.md + candidates.json + others.json + groups.json   one brief per open flaky/unknown entry; the board's Candidates tab files (generated; never edit)
pipe                 ──► stdout JSON                   board pipe counts: to_classify (unknown, status new) and candidates (flaky, new/regressed), among the listed candidates with no board record
annotate             ──► manual.json + out/backlog.json    status / owner / notes (`--notes` replaces, `--append-notes` adds a dated line) / classification_override / fixed_by / board / cause
cause                ──► causes.json                   create or edit a cause: title, mechanism, evidence, fix idea, board record
backfill --repo      ──► manual.json + out/ fixed_by         from "fixed by #NNNN" notes (merge commit found with git log)
seen                 ──► stdout                        run already classified? error already seen? already fixed?
extract [--refresh]  ──► extracts/<job>.txt            the failure output of each cached job log and its surroundings (committable)
rebuild-check        ──► stdout                        is out/backlog.json what the committed inputs alone give?
  --from-cache                                         also: are failures.jsonl and runs.jsonl what today's parser gives from the cached logs?
board-files          ──► out/board/{candidates,others,groups}.json   the Candidates tab files of every state dir, merged (no --dir)
board-ops plan       ──► out/board-ops/batch-NN.json   db_write calls that publish out/board/ to the board's database (no --dir)
board-ops finish     ──► out/board-ops/final-NN.json   the last calls: index documents, build done, lock released
all [--repo] = parse + classify + report + candidates
scan-report [--base REV] ──► stdout  the Totals, Checks and Outcome of a SCAN-<date>.md against a commit, each count with a second one
scan --until D [--repo] = collect, collect --all-runs, collect --reruns, all, resolve --full-logs, all, link --quick, all; writes only `until` into scan.json
```

### Files (commit the inputs and `manual.json`; `cache/` and `out/` are git-ignored)
Every command takes `--dir <state dir>` (`symfony`, `pr`, `ai`, `ux`, `maker-bundle`; the dir must hold `scan.json`). Commands that read `out/backlog.json` re-classify first when `out/STAMP` (a hash of the inputs and of the script) is missing or stale.

| file | content |
|---|---|
| `allruns.jsonl` | every completed run of the window, green ones included (`collect --all-runs`): `run_id, workflow, event, branch, sha, created_at, conclusion, run_attempt`. Used to detect series (branch breakages). |
| `runs.jsonl` | run ledger: `run_id, workflow, event, branch, sha, date, conclusion, failed_job_ids, parsed_job_ids, unattributed_job_ids`. `collect`/`ingest-mcp` skip a run listed here unless `--force`. |
| `failures.jsonl` | every (failure, job) record, each failure written once. A failure line holds `key, sig, kind, section, component, excerpt` and `jobs`, the ids of the jobs it was read in (the same test with another excerpt or component is another line). A job line holds `job_id, run_id, job`. The record of a failure in a job is those two lines plus `branch, workflow, event, sha, date, base` of the run in `runs.jsonl`, so the two files are committed together; a job with no job line, or a run missing from `runs.jsonl`, stops the command. Records of jobs whose log isn't in your `cache/` are kept, so an agent without the cache never loses history. A line with a key and no `jobs` is a whole record (the layout before 2026-12-14): it is still read, and the next `parse` rewrites the file. |
| `manual.json` | entry id → non-default manual fields (+ `links`, `links_searched`, `regressed_runs`). Written by `annotate`, `link`, `backfill`, `classify --repo`. Committed. |
| `causes.json` | cause slug → `title`, `mechanism`, `evidence` (list of lines), `fix_idea`, `board` (the record of its fix, set at Pick; one cause per record at most). Written by `cause`. Committed. |
| `out/backlog.json` | entries keyed `key#sig` (derived, git-ignored). Manual fields: `status`, `owner`, `notes`, `classification_override`, `fixed_by {pr, merged_at, commits{branch: sha}}`, `board` (board record, e.g. `fix-12`), `cause` (slug of `causes.json`). Computed: `fix_check {open_branches, regressed_runs}`. |
| `extracts/<job>.txt` | what triage, fixer and reviewer read of a failed job, from its cached log (`extract`): `artisan test` (Collision) and PHPUnit output alike. Kept lines are `<line number>: <line>`, timestamps kept, colours stripped, URLs cut to their host, `...` at each gap: the header line (`# job <id> run <id> <name> (<n> lines; extract v<N>)`); each failed (`⨯`) or warned (`!`) test of the Collision listing with 3 lines before, 1 after and its class header; each failure block (Collision `FAILED …`, PHPUnit `N) Class::method`) up to 60 lines or the next block; the summary lines (`Tests:`, `Duration:`, `Time:`, `ERRORS!`, `FAILURES!`, `OK (`, `There were N …`); the 25 lines before and 2 after each `##[error]`, PHP fatal, segmentation fault, premature end or `KO src/…` line; every `##[group]Run` step header. The content depends on the log alone (a rebuild gives the same bytes); a file of the current version is kept unless `--refresh`, an older version is rewritten. An analysis may commit the directory: measured at 5.5 % of the log text on 1,273 `artisan test` logs (median 5.2 KB, largest 425 KB) and 8.8 % on 172 symfony PHPUnit logs, each test record's excerpt found in its job's extract. Not git-ignored. |
| `out/BACKLOG.md` | ranked table (generated, git-ignored). |
| `out/candidates/` | one `<component>--<method>--<sig>[--open-<branches>].md` per candidate (class `flaky` or `unknown`, status `new`, `triaged`, `fix-proposed` or `regressed`, or a branch a fix does not reach; no kind `fatal`, `unattributed`, `infra` or `setup`, no expired watch: **Candidates tab groups** below) + `README.md` index, and the board's Candidates tab files (generated, git-ignored): `candidates.json` (the fixer targets, one record per brief), `others.json` (every other backlog entry, its 3 latest jobs) and `groups.json` (the cards). Every record of the first two carries `repo`, `group` (see **Candidates tab groups** below), `cause` and `board` (the cause's record, else the entry's own); together they hold each backlog entry exactly once. |
| `out/board/` (next to the script) | `board-files` output: the three files of every state dir merged (see **Candidates tab files**). |
| `out/board-ops/` (next to the script) | `board-ops` files: `plan.json`, `batch-NN.json`, the saved `answer-NN.json`, `final-NN.json` (see **Candidates tab files**). |

### Error signature (`sig`)
`sig` = first 8 hex chars of sha1 of the excerpt (the first error line) after normalisation: URLs, absolute paths, hex ids/SHAs, durations, ports, `#N` and every other number are replaced by placeholders. The same test failing with a different message gets a different entry. `UNATTRIBUTED`, `TIMEOUT` and `INFRA` keys use one constant signature (their excerpt is a log tail). Old key-only entries are migrated on the first `classify`: each signature found in their occurrences becomes an entry that inherits the manual fields.

### Fix tracking
- Record a fix: `annotate '<regex>' --fixed-by 68318 --merged-at 2026-11-23T09:07:50Z --fix-commit 7.4=cc3c1c9a3d8` (repeat `--fix-commit` per branch if the fix was merged separately). `backfill --repo <upstream clone>` does it for every entry whose notes say "fixed by #NNNN" / "merged on X.Y by #NNNN", using the first-parent merge commit on the lowest branch.
- `classify`/`all` with `--repo <upstream clone>` (branches fetched as `origin/X.Y`, history back to the fixes) checks every occurrence on a branch at or above a fix branch with `git merge-base --is-ancestor <fix> <occurrence sha>`. An occurrence that contains every recorded fix commit (of its branch and the branches below) sets status **`regressed`** (`fix_check.regressed_runs`). When a fix was lost and re-applied (e.g. dropped by an upmerge, then fixed again), add the second commit with `--fix-commit`: occurrences that predate it are no longer regressions. Example: `DelayStampTest::testDelayUntil`, fixed on 6.4 by b50d46e1f8c, lost on 8.x by the upmerge, re-fixed by 6c08ec58783 (7.4, 2026-11-24). Without `--repo` the previous result is kept, so output stays deterministic.
- An occurrence on a branch *below* every fix branch is not covered by the fix (`fix_check.open_branches`): the entry gets its own candidate file `…--open-<branches>.md`, even when its status is `fixed`.
- **Date fallback**, for a fix recorded with no commit (`fixed_by.merged_at` set, `fixed_by.commits` empty) in a state dir whose `scan.json` sets `base_branch`: a push run on that branch created after `merged_at` (`allruns.jsonl` `created_at`, else the run date; with a bare date on either side only a later day counts) sets status **`regressed`** (`fix_check.regressed_runs`), with or without `--repo`. It differs from the commit check: it reads dates, not ancestry, so it trusts that every push on the base branch after the merge holds the fix (a force-push or a revert breaks that); it never looks at PR runs (their head commit may predate the merge) nor at other branches (the commit check covers every branch at or above a fix branch); and it needs no clone. Record `--fix-commit` to get the commit check instead.

### Out-of-scope branches
`scan.json` `out_of_scope_branches` (now `["5.4", "6.4"]` in `symfony/`: maintainers may still backport there, but this KB doesn't work on it) lists branches whose runs are out of scope: a push on the branch, a PR targeting it, or a PR opened from it in this repository (a fork's branch of the same name is not). Their occurrences never make a candidate. `candidates` ignores them when deciding eligibility and the `--open-<branches>` files; they stay in `backlog.json` and `BACKLOG.md` as history, and `collect`/`ingest-mcp` still record them.

`scan.json` `base_branch` (optional): the base branch written in every worker brief, and the branch `parse --repo` reads a test file on when a cut test name has no failing commit to read it at. Without it the brief says "lowest branch with an occurrence", which suits repositories with version branches.

### Lookups (`seen`)
```bash
python3 flaky_scan.py --dir symfony seen --run 45144322785      # in runs.jsonl? which entries did it produce?
python3 flaky_scan.py --dir symfony seen --job 137589730919
python3 flaky_scan.py --dir symfony seen --excerpt 'Failed asserting that 2.3 is less than 1.0.' --key AsyncDecorator   # same signature seen before?
python3 flaky_scan.py --dir symfony seen --key 'DelayStampTest::testDelayUntil' --occurrences 5   # where and when did it fail last?
```
Each hit prints `id | class | status [fixed_by=#PR] [open_on=…] | first | last | occurrences`; `--occurrences N` adds its N latest occurrences, one line each: `date branch sha run <id> job <id> <job name>`. Use it instead of a `grep` in `failures.jsonl`, whose lines name jobs only by id.

**Determinism contract:** the same `cache/` (and, with `--repo`, the same upstream clone) always gives byte-identical
`failures.jsonl`, `runs.jsonl` and everything under `out/`; running `all` twice gives an empty `git diff`. No wall-clock time is used,
everything is sorted, the time window is explicit, and network answers are cached.
`classify` is incremental:
- occurrences from older windows are kept;
- a re-parse is authoritative for the jobs it covers;
- the manual fields (`status`, `owner`, `notes`, `classification_override`, `fixed_by`, `board`, plus `links`, `links_searched` and `fix_check.regressed_runs`) live in `manual.json` (entry id → non-default fields) and are never overwritten, except that `classify --repo` sets `status` to `regressed` when an occurrence contains the fix, and `classify` does when the date fallback of **Fix tracking** flags a run. `classify` reads no previous backlog.

## Other repositories (`--dir <repo>/`)
Each repository has its own state directory next to the script: `symfony/` (symfony/symfony push runs), `pr/`, `ai/`, `ux/`, `maker-bundle/`; same files, run with `python3 flaky_scan.py --dir maker-bundle …` (paths are relative to `flaky-scan/`). A new repository: create `<dir>/scan.json` with its `"repo"` first.
Its `scan.json` sets `"repo"` (links, search, `collect`) and an optional `"parser"` block (options listed in `PARSER_OPTIONS` at the top of the script):
`data_set_in_key` (key `Class::method@<data set>`), `ignore_key_prefixes` (nested `App\` output of generated apps), `nested_excerpt`, `ci_errors` (`##[error]` annotations of PHPStan/setup steps → `CI-ERROR …`, real unless a flaky pattern matches), extra `infra` / `real_patterns` / `flaky_patterns`, `drop_flaky_patterns` (labels of built-in flaky patterns too generic for this repository's tests), `series_any_job` (a series is keyed on workflow + branch, not on the job, for test suites sharded across jobs whose split moves; a failed run then counts as "the key passed" only when every failed job of that run stopped on test failures), `test_paths`, `component_regex`.
`collect` takes its default `--workflows` and `--events` from `scan.json`, else the symfony/symfony workflows and `push`.
Without `repo`/`parser` the symfony/symfony behaviour is unchanged (`all` on this directory gives an empty diff).
Generic parser fixes: `There were N skipped/incomplete tests:` sections are no longer read as failures; `1) Error` + "The data provider specified for X::m is invalid." is keyed on `X::m`.

### scan.json options to decide (read the CI workflow first)
For a new state directory, settle these before the first `all`:
- How are tests split across jobs? Shards whose content moves from run to run need `series_any_job: true`.
- Do pushes run CI on feature branches, or only pull requests? A PR-heavy repository: `pr_commit_identity: "branch"`,
  and `maintained_branches_regex` for the branches that count as maintained.
- `base_branch`: the branch fixes start from (the checklist's base), written in the worker briefs.
- Namespace to file: `test_paths` (`[["Tests\\", "tests/"]]`) and `component_regex` (names the candidate files).
- Framework output worth keeping in the signature (e.g. an exception the framework prints after the test result).
- Start with `mass_failure_min_tests: 5` and `candidate_min_branches` off; read the first `out/candidates/README.md`,
  then tune. `drop_flaky_patterns` when a built-in flaky signature is a plain assertion failure in that codebase.
- Not PHPUnit: the scanner reads PHPUnit, Playwright and Vitest output (parsers below); Pest's default printer is not
  parsed.

### symfony/ux (`ux/`, scan 2026-11-28, window 2026-08-30..11-28)
Run with `--dir ux`. Its `parser.infra` adds Docker Hub, npm, pnpm-runtime and composer (Windows lock, bad zip) rules; Playwright headers ending in a `────` rule are trimmed. Besides `repo`, its `scan.json` `parser` block uses the classification options:
- `pr_commit_identity: "branch"`: pull-request pushes of one branch count as one commit, and a failure seen on one PR branch only stays `unknown` ("likely caused by the PR").
- `same_commit_rule: "majority"`: "≥ 3 jobs of one commit → real" only when that holds for most failing commits (the Mercure browser test hit 3 jobs of 1 commit out of 36).
- `single_job_real_commits` + `single_job_real_jobs` (`lowest|dev`): a test failing in one dependency job on ≥ N commits is a dependency break (real). Not for any job: a sharded Playwright suite runs each test in one job only.

### symfony/ai (`ai/`, scan 2026-12-01, window 2026-11-10..12-01)
Run with `--dir ai`, no parser change. Workflows `ci.yaml` (calls `tests.yaml` since 2026-11-14), `tests.yaml`, `tests-high-volume.yaml`; `pr_commit_identity: "branch"` and `same_commit_rule: "majority"` because 57 of 68 failed runs are pull requests. `collect` needs `--all-runs` and `--reruns` as separate calls (each returns early), and `gh` failed transiently on `…/jobs`: re-run it, it skips fetched runs. Result and verdict: `ai/SCAN-2026-12-01.md` (2 flaky, 14 unknown, 31 real).

### symfony/symfony pull_request runs (`pr/`, scan 2026-12-02, window 2026-09-03..12-01)
Run with `--dir pr` (`collect --events pull_request`, then `--all-runs` and `--reruns` as separate calls). The push backlog is in `symfony/`; `pr/` takes its decisions (`inherit_decisions_from`), and the board shows a signature found in both as one record. A PR run's `head_branch` is the contributor's branch and can be named `7.4`, `8.2` or `patch-1` in a fork, so `collect` records PR runs as `branch` = `<head owner>:<head branch>` (the PR head label: never matched by `maintained_branches_regex`, one identity per fork branch) and `base` = the PR base branch (looked up with `pulls?head=<label>`, since `pull_requests` is empty for fork runs; cached in `cache/prs/<label>-<sha1(label)[:8]>.json`, the label with every character outside `[\w.-]` as `_`, the hash so that `abc:fix/foo` and `abc:fix_foo` keep one file each; files of the older `<label>.json` form are no longer read, so each label is looked up once more; one lookup per label, `--jobs` at a time). `out_of_scope_branches`, `fix_check` and the `--open-<branches>` files use `base`; push rows carry no `base`, so the other directories are unchanged. `parser`: `pr_commit_identity: "branch"`, `same_commit_rule: "majority"`. Result: `pr/SCAN-2026-12-02.md`.

### Parsers (one per log format)
`parse_log` runs every enabled parser over the whole log, each with its own state, then `merge_records` keeps the records in order of appearance and ranks them: test-level records explain the job; otherwise a `setup` step; otherwise `infra`. `ci_error` is a fallback that runs only when nothing else was found. One job can mix formats (ux unit-tests run PHPUnit for ~20 packages; pnpm runs Playwright for several packages), so there is no per-job dispatch.

| parser | reads | options (`"parser": {"<name>": {...}}`; the flat keys still work) |
|---|---|---|
| `phpunit` | result sections (skipped/incomplete sections ignored; an unexpected HTTP status gets Laravel's last-request exception appended to its excerpt), fatals, `An error occurred inside PHPUnit.`, `Timeout src/…` | `data_set_in_key`, `ignore_key_prefixes`, `nested_excerpt` |
| `collision` | `php artisan test` output: the listing's `⨯ <description>` lines under `FAIL <class>`, paired in order with the `FAILED` blocks that carry the message. The method name is rebuilt from the description (`should list x` → `testShouldListX`); a name cut by the terminal width keeps a trailing `…` unless `parse`/`all --repo <clone>` finds the one method of the test file that starts with it (else the name the previous `failures.jsonl` gave the same job is kept). An exception's excerpt is `<short class>: <message>` | `ignore_key_prefixes` |
| `playwright` | `  N) [project] › file:L:C › title` + first `Error:` line; `N flaky` summary → kind `retried` (flaky) | — |
| `vitest` | ` FAIL  file > suite > test` + first `…Error:` line (only checked on a synthetic log so far) | — |
| `step` | `STEP_KEYS`: composer "requirements could not be resolved", Playwright browser unsupported on the runner, "command not found" → kind `setup` (real) | — |
| `failed_step` | the step a job died in (the last `##[group]Run <command>` before `Process completed with exit code`, or before the first `##[error]` line when there is none), matched against `rules`: `[step command prefix, message regex or "", kind, key label]`, first match wins; an empty prefix matches any step. Kind `setup` → key `STEP <label>` (real: the branch's own code), kind `infra` → key `INFRA <label>` (the CI environment); an empty label uses the prefix. Excerpt: the regex hit, else a PHP fatal, else the message of a console exception box, else the first line with `error`. A test record of the same job wins over it | `rules` |
| `infra` | `INFRA_KEYS` (composer zip / packagist, jsDelivr 503) + extra rules | `infra` |
| `ci_error` | `##[error]` annotations except `Process completed…` | turned on by `ci_errors: true` |

`"parsers": [...]` picks them; the default is `phpunit` + `infra` (+ `ci_error` with `ci_errors`), i.e. the symfony/symfony behaviour. ux uses `phpunit, playwright, vitest, step, infra`. JS keys are `<package>/<file> › <describe> › <title>` (package from the pnpm `##[group]@pkg@ver : script src/X/assets` line).
`apply_parser_config` rebuilds `INFRA_KEYS` / `REAL_PATTERNS` / `FLAKY_PATTERNS` from their defaults, so several configs can be loaded in one process.

**`python3 flaky_scan.py selftest`**: parses `selftest/<case>.log` with the parser block of the `scan.json` directory named in `selftest/cases.json` and compares with `<case>.expected.json` (`--update` rewrites them). The method's cases read only configs under `selftest/configs/` (`generic`, and fixtures holding the parser blocks of the `maker-bundle`, `ux` and `symfony` state dirs as of 2026-12-09), so they pass in the method repository alone; selftest fails on a method case that names a state directory. An analysis keeps the cases it builds from its own CI logs in `selftest-analysis/`, same layout (`cases.json` maps a case to a directory relative to `flaky-scan/`, usually its state dir; `<case>.log`; `<case>.expected.json`): selftest reads it when it exists and reports its cases as `selftest-analysis/<case>`. Cases cover the maker-bundle rules (skipped sections, nested run + `App\` prefix, invalid data provider, ci_error vs infra), Playwright with a retried test, Vitest, step over infra, and, with the rules of `selftest/configs/generic/scan.json` on synthetic logs, every `failed_step` path (`failed-step-*`: setup with a console exception box or a PHP fatal, infra with and without a message regex, a rule with an empty prefix, segmentation fault, runner shutdown, a test failure before a segmentation fault where the test record wins, no rule matched and no `Run` group, both expected `[]`) and the `collision` parser (`collision-*`: exception block, data sets, a cut name, an HTTP 500 with its last-request exception). Inline cases cover `board_group`, `cause_groups`, the `cause` command, `annotate --cause`, the candidates split, `board-files`, `inherit_decisions_from`, the merge across dirs, `parse --strict`, `rebuild-check --from-cache`, the incremental parse, `link` (pacing, search cache, skips), `collect`/`resolve` in parallel, `classify` (commit-wide breakage, a re-run pass over a real pattern), the `fix_check` date fallback, `scan` (order, windows, scan.json bytes), `scan-report` (every count and its second one), `extract` and the monthly archive. Run it, plus `all` on every state directory with an empty `git diff`, after any parser change.

**`python3 flaky_scan.py --dir X rebuild-check`**: copies X's failures/runs/allruns.jsonl, scan.json and manual.json into an empty temp dir, runs parse (no cache) + classify with no previous backlog and no `--repo`, and prints the ids whose entry differs from X/out/backlog.json (classified first if stale, without saving `manual.json` or `out/STAMP`: the check never writes X's inputs, and the next reader classifies again) (full compare, manual.json included), plus `manual.json: <id>` for a manual.json id with no failures.jsonl record. Exit 1 when any differ.

**`rebuild-check --from-cache`** also re-parses every cached full job log of X in the temp dir, with nothing carried over from `failures.jsonl` and `runs.jsonl` except the records of jobs with no full log in `cache/` (counted in its last line), and prints the records and rows only one side has (`<file> committed only: …` / `rebuilt only: …`). `parse` is incremental: a job that now parses as `UNATTRIBUTED` only keeps its attributed records (the cached log may be a tail), and `runs.jsonl` keeps its rows and job ids, so a rule that stops matching changes neither file; this check shows it, and **`parse --strict`**, then `all`, applies it: a job whose full log is in `cache/` keeps only what today's parser reads in that log (a log the job metadata marks as a tail keeps its old records). Both need `cache/`, so they run where `collect` ran; without a cache `--from-cache` stops and `--strict` changes nothing.

**Incremental parse.** `parse` (and `all`) keeps what each cached job log gives in `cache/parse/<job>.json` (git-ignored). The entry is keyed by the sha1 of the parser code, the `scan.json` `parser` block, the job meta and the log's bytes. A job whose key is unchanged is not read again, so any change to one of those four re-parses the job. The parser code is what `job_records` reaches by name in the script (functions, classes, constants), plus every function, and the `if __name__ == "__main__":` block, that writes one of those globals (assigns or deletes into it, or calls any method on it: `apply_parser_config`, which rebuilds the rule lists; in that block, which runs at module scope, a plain `X = ` or `del X` too) and every top-level statement that is not a def, a class, an assignment, an import or that block, found by `parser_source_key` from the source and hashed as its syntax tree (a comment or a blank line keeps the cache, a decorator or a Python upgrade drops it): an edit elsewhere (collect, classify, report, the selftest) keeps the cache. Its limit: a write through an alias (`k = INFRA_KEYS; k.pop()`) in a function it does not reach, or in that block, goes unseen; `parse --full` or `rebuild-check --from-cache` (which never uses this cache) catches it. On a synthetic dir of 746 jobs, a parse after a `cmd_report` edit took 12.3 s with the whole-script key (746 logs read again), 0.25 s now (none). `--full` reads every log again. The last line counts the logs parsed and the ones taken from the cache. The output is byte-identical either way; `--strict` is applied after the cache, so it is the same too. `rebuild-check --from-cache` never uses the cache: it is the check that today's parser, run on the logs, still gives the committed files. Logs are read as a stream, and equal lines share one string, so a runaway log costs little memory: one pr/ job logged 11.3 million lines, only 833 of them distinct. On pr/ (746 jobs, 69032 records), `all` took 570–645 s and 5.6–5.9 GB before this. Now it takes about 125 s and 0.3 GB with an empty `cache/parse/`, and about 15 s and 0.3 GB with nothing changed. On symfony/ it went from 41 s to 21 s cold and 3.4 s warm.

## Quick start

### A. Agent with `gh` and full API access (normal laptop / CI)
A scan that extends a state dir's window is one command:
```bash
python3 flaky_scan.py --dir symfony scan --until 2026-11-27 --repo ../../symfony   # --since D for a first scan
```
**`scan`** runs the recipe below in order, `--repo` passed to every `all`:
1. Counts the failed runs created in the overlap window (`--overlap`, default 14 days before scan.json `until`, not before `since`) that neither `runs.jsonl` nor `cache/runs/` holds, and prints the count; failed runs are collected from the previous `until`, or from the overlap start when that count is not 0.
2. `collect --all-runs` and `collect --reruns` over the overlap window to `--until`: `--all-runs` overwrites the row of every run it lists and the runs API filters on the run's creation date, which a re-run keeps (longest delay measured from creation to the latest attempt: 9.81 days).
3. Writes `until` (and `since` on a first scan) into scan.json and changes no other byte of the file, so a hand-kept layout stays; `collect` alone still rewrites scan.json through `jdump`.
4. `all`, then `resolve --full-logs` (after `all`, so the unattributed jobs of the new runs are in `failures.jsonl`), `all`, `link --quick`, `all`.
5. `--extract`: `extract` (new jobs only).
6. `--archive-month YYYY-MM --archive-dir DIR`: the cached logs (decompressed) and job metas of the runs created that month (`allruns.jsonl`, else `runs.jsonl`, else `cache/runs/`) in one `DIR/<state dir>-logs-<month>.tar.xz`, members sorted, times zeroed; refused, before the scan starts, when any git work tree holds `DIR` (symlinks resolved) or the month is not `YYYY-MM`. An existing archive of that month is merged, never shrunk: a log no longer cached stays, a cached one replaces its archived copy, so archiving again after pruning the cache loses nothing. The logs are the only copy of what the parser read (`failures.jsonl` keeps the first error line, `extracts/` the surroundings): a parser fix is retroactive only where a log is kept, and GitHub drops them after about 90 days. Measured: one month of 443 `artisan test` logs, 73.8 MB of text, gives 5.1 MB in 17 s.

**`scan-report [--base REV] [--no-gh] [--since D]`** prints, before the scan is committed, what a `SCAN-<date>.md` needs, each count followed by a second, independent one and `agree` or `DISAGREE` (a disagreement is investigated before the figure is written down). Both sides, the state dir now and its inputs at `--base` (default `HEAD`), are rebuilt in temp dirs from their inputs alone (no `--repo`, no cache), so backlog and candidate counts are like for like; the state dir is not written.
- `runs.jsonl` and `allruns.jsonl`: rows added, lost and changed by run id; second, the lines only one side has (a changed row is one line on each side).
- Failure records added and lost (record by record); second, the job ids summed over the failure lines.
- Backlog entries added (by class), reclassified (listed), status changed and lost; second, the distinct `key#sig` of the records.
- Candidate files added and removed (listed); second, the `candidates.json` records.
- Fetch errors of the last `scan`, by HTTP status: `collect` writes each failed job list or log as an `error` line of `cache/collect-progress.log`, `scan` a `scan start` line; second, the progress lines' `N errors` summed.
- `rebuild-check --from-cache` where the cache holds logs; second, `rebuild-check` on the inputs alone.
- Outcome: per month of run creation, from `allruns.jsonl`, the completed runs (conclusion success or failure), the share green after a re-run (success, `run_attempt` > 1) and the share failed; second, the `runs.jsonl` rows of the month, which can only be fewer (a month where they are more is flagged: `collect --all-runs` did not cover it).
- scan.json `report_workflows` (optional list of workflow files not scanned): runs green after a re-run per month, listed a week at a time from `--since` (default scan.json `since`) to `until`, no log fetched, no second method; `--no-gh` skips it.

The same steps by hand:
```bash
cd flaky-scan   # symfony/collect90.sh does this for a long window
python3 flaky_scan.py --dir symfony collect --since 2026-11-20 --until 2026-11-27            # push runs, 3 workflows
python3 flaky_scan.py --dir symfony collect --since 2026-11-20 --until 2026-11-27 --events pull_request --branches 8.2   # optional
python3 flaky_scan.py --dir symfony all --repo ../../symfony   # upstream clone with origin/X.Y fetched
python3 flaky_scan.py --dir symfony link --quick          # 1 search call per new term, paced from the API's rate-limit headers
python3 flaky_scan.py --dir symfony all
```
`collect` downloads the **full** job logs, so the `UNATTRIBUTED` rows usually go away.

**`collect` speed.** `--jobs N` (alias `--parallel`, default 4) runs up to N `gh` calls at a time: the job lists of the next runs and their failed job logs. The results are still written in run order and job order, and `cache/runs/<run>.json` is written last for each run. So an interrupted `collect` leaves only complete runs behind and resumes after them. `--jobs 1` is the old sequential behaviour.

**`collect` and the API quota.** Logs are the bulk of the REST calls: psalm's first collect fetched 9,200 failed-job logs from 1,935 runs.
- **Log zip:** a run attempt with 2 or more failed logs to fetch takes them from its log zip (`runs/<id>/attempts/<n>/logs`), in one call. A job's whole log is the zip's root file `<n>_<job name>.txt`, matched on the letters and digits of the job name (the zip writes `/` as `_`). The text is stored as `gh api …/jobs/<id>/logs` gives it, byte for byte (checked on psalm run 43746529507). A job whose file is not found exactly once, or every job when the zip call fails, is fetched alone. A single failed log keeps the per-job call.
- **GraphQL job lists:** the failed jobs of the latest attempt are listed 50 runs per GraphQL query (check runs filtered on `LATEST` and `FAILURE`, by the runs' `node_id`; a check run's `databaseId` is the job id). That takes the lists off the REST quota, since GraphQL has its own. A run left out (a failed query, over 100 failed jobs) is listed over REST. `--reruns` still lists each earlier attempt over REST, because the zip needs the attempt number.
- **Expected saving:** on psalm, 11,135 REST calls drop to about 1,814 (−84%), plus 39 GraphQL queries. It's about −60% on `pr/` and `symfony/`, where a failed run usually has one failed job.
- **Rate limits:** on a primary rate limit, `gh()` waits for the reset of the call's resource (read from `rate_limit`, which costs no quota), up to `GH_MAX_WAIT` (3,700 s) in all. A secondary limit backs off from 60 s, and a 5xx from 10 s. Every 100 calls, `throttle` checks the quota and sleeps until the reset under 200 calls left. A call that still fails on one of these raises `GhRetryable`. Its run is **not** saved (progress line `retry later`), so the next `collect` fetches it again. A 404 or 410 (logs gone) stays a permanent error: the run is saved and the error counted.

**`link` speed and what it skips.** `link` searches `repo:<repo> <term>` once per term: the method name, plus the test class without `--quick`. That one query returns issues and PRs together; the `pr` flag comes from the item. Its pace follows GitHub's answer: the time left in the rate-limit window is spread over the calls left (`x-ratelimit-remaining`, `x-ratelimit-reset`), with at least 2.1 s between calls (30/min). When no call is left, it waits for the reset, so another process searching with the same token slows it down instead of failing it. `--sleep S` raises that minimum. Its last line says how many calls it made, how many the cache answered, and how long it waited. `--dry-run` counts without searching.
- **Cache:** `flaky-scan/.cache/search/<owner>_<repo>/` (git-ignored), one per repository, shared by the state dirs of that repository (`symfony/` and `pr/`). The older per-dir `<dir>/cache/search/` of this dir and of the other dirs of the same repo are still read, including their two-query files (`is:issue` + `is:pull-request`). What is found there is copied into the shared cache.
- **Already searched:** an entry with `links`, or with `links_searched` (the UTC date of its last search, kept in `manual.json` even when nothing was found), is not searched again on any machine. `--refresh` searches it anyway.
- **No candidate file:** an entry that gets no candidate file is skipped. That is the single-branch noise of `candidates` (scan.json `candidate_min_branches`, no re-run pass, not annotated): in `pr/`, about 480 of 770 entries. `--all-entries` searches them too.

### B. Agent with only the GitHub MCP tools
Not the default in Claude Code cloud sessions: a session sourced from (or attached to) the repo has full `gh api` access to runs and job logs and no MCP Actions tools, so it uses **A** (KNOWLEDGE.md section 2, "CI helper", 2026-12-04). Use B only when the MCP Actions tools exist and `gh api` can't reach the repo. MCP logs are capped at 5000 lines.
1. `mcp__github__actions_list` `list_workflow_runs`: use `resource_id=<workflow>.yml`, `event=push`, `status=completed`, `perPage=100`.
2. Take each failed run id and call `mcp__github__get_job_logs` with `run_id=<id>`, `failed_only=true`, `return_content=true` and `tail_lines=5000`.
3. The harness saves oversized results to `…/tool-results/*.txt`. Feed those files in as they are:
```bash
python3 flaky_scan.py --dir symfony ingest-mcp '/root/.claude/projects/*/*/tool-results/mcp-github-*.txt'
python3 flaky_scan.py --dir symfony all --repo <upstream clone> && python3 flaky_scan.py --dir symfony link --quick && python3 flaky_scan.py --dir symfony all
```
The `ingest-mcp` summary line says how many runs were new and how many were skipped because they are already in `runs.jsonl`.
Set the window by hand in `scan.json` (`since`/`until`/`workflows`/`events`), because `collect` isn't used.

## How to continue the backlog (agent protocol)
1. **Extend the window:** run `collect` or `ingest-mcp` for the new dates, then `all --repo …`. New occurrences are merged into existing entries; runs already in `runs.jsonl` are skipped. Before triaging a failure by hand, ask `seen` (run, job or first error line).
   Re-fetching a few job logs for triage (`save_job` + `gh api …/jobs/<id>/logs`, then `extract`/`all`) is safe: `parse` takes the run's branch, sha and date from `runs.jsonl` when `cache/runs/<run>.json` is missing (before 2026-11-30 those records were rewritten with branch `?` and no date).
2. **Work from `<dir>/out/candidates/README.md`.** Each candidate file has the runs table (run and job links), notes, related PRs, the matching pattern rows (`PATTERNS.md`, `KNOWLEDGE.md` section 6), the fix status and a worker brief. The files are generated: change the backlog with `annotate`, then run `all`.
   - **Investigate:** read the test, then search the excerpt and the method name.
   - **Check whether a fix already exists:** open the PRs listed under `links`. Links are *candidates* found by full-text search and some are noise. When a fix merged, check that no occurrence is dated after the merge.
   - **Record the outcome**, always with `annotate`. Never hand-edit anything under `out/`; commit `manual.json`:
     ```bash
     python3 flaky_scan.py --dir symfony annotate 'testRender#1b60bd89' --status fix-proposed --owner my-agent --board fix-12 --notes 'branch fix-…'
     python3 flaky_scan.py --dir symfony annotate 'SchemaTool' --override real --all-sigs     # every signature of that key
     python3 flaky_scan.py --dir symfony annotate 'testParse#3afb' --fixed-by 68441 --fix-commit 6.4=3fe9efa8326
     python3 flaky_scan.py --dir symfony all
     ```
     Statuses: `new → triaged → reported → fix-proposed → fixed`, `regressed` (set by `classify --repo`), or `wontfix` / `not-flaky`. An entry stays a candidate, with its file, while `fix-proposed` (the reviewer still reads the brief). A verdict leaves the entry a next action, so `annotate` refuses status `triaged` with class `flaky` and no cause or board record (name the cause: **Causes** below) and status `triaged` with class `real` (that is `not-flaky`); `--status not-flaky` sets the override `real` on a `flaky` or `unknown` entry unless `--override` says otherwise. A call that only edits owner, notes or fix fields is no verdict and is not checked. `annotate` matches the regex against entry ids (`key#sig`) and needs exactly one hit unless `--all-sigs`.
3. **`UNATTRIBUTED <job>` rows:** run `resolve --full-logs` (without it, a job whose annotations name the failure gets no full log, so `all` can't re-attribute it). It tries the stored tail, then check-run annotations, then the full log (signed URL from MCP `get_job_logs return_content=false`, passed as `--log-urls urls.json`, or `gh api …/logs`), then none. Query strings are scrubbed; never commit `urls.json`. `--parallel N` (default 4; `--jobs` already lists extra job ids) resolves N jobs at a time: their annotations and full logs are fetched together, but logs, `resolve.json` and `RESOLVE.md` are written in job order, the same as a sequential run (`--parallel 1`). A full log already in `cache/` is reused, with no `gh` call and the row a download would give. Such a log has `"full": true` in its `cache/jobs/<job>.json`: `collect` and `resolve` set it when they store a whole `…/logs` download, `ingest-mcp` (tails) never does. A meta written before this marker existed (2026-12-09) is not trusted, because an MCP tail looks the same: its log is downloaded once more, then marked. Annotations are kept in `cache/annotations/<job>.json` once a call succeeds (a finished job's annotations no longer change; an error is not kept) and reused on the next run. `--refetch` downloads logs and annotations again. The summary line counts the reused logs. The stored log is read once, as a stream: a runaway log costs little memory (a synthetic 1.1-million-line log took 9.9 s and 0.97 GB before this, 4.5 s and 32 MB after). Then run `all`. Fallback: the failing test wasn't in the stored log. Re-fetch that job's full log with `gh run view --job <id> --log` (or path A), then run `all`. The row then splits into real test keys.
4. **Tune the rules, not the output.** The `REAL_PATTERNS` and `FLAKY_PATTERNS` lists sit at the top of the script and the first match wins. After editing them, run `all` and compare `out/backlog.json`/`out/BACKLOG.md` with a copy taken before.
5. **Several agents at once:** split the work by `--match` regex or by component, and give each agent its own `--owner`. Commit `scan.json`, `failures.jsonl`, `runs.jsonl`, `allruns.jsonl` and `manual.json`. Never commit `cache/` or `out/`. On a conflict in `failures.jsonl`/`runs.jsonl`, keep the lines of both sides and re-run `parse` (the merge is order-independent: two lines for one failure are joined); in `manual.json`, keep both sides' entries.

## Classification rules (first match wins, same for every repository)
**flaky** = fails, then passes on the same code (the job had to be re-run although the branch is fine).

| result | rule |
|---|---|
| unknown | `UNATTRIBUTED` (the failing test isn't visible in the log) |
| real | PHPUnit deprecation entry |
| infra | CI infrastructure (`INFRA …` keys: apt, composer download, Docker Hub, npm…): shown apart, not a test |
| flaky | **passed on re-run**: one failure in a run whose re-run passed on the same commit is enough (`collect --reruns`); it wins over the error text of the next row (a class missing from the CI environment reads like an API break) |
| real | `REAL_PATTERNS` + scan.json `real_patterns`: `cannot extend final class`; `is deprecated`; class not found / undefined method |
| real | **branch breakage**: every occurrence is in a *series*, i.e. the same `key#sig` fails in the same job on ≥ `series_min_runs` (3) consecutive runs of a branch with no green run in between (needs `allruns.jsonl`); an isolated failure within 24 h of such a series on another branch belongs to it (upmerge) |
| | *rules below only look at occurrences outside a series* |
| real | the same key fails in ≥ 3 jobs of one commit (breaks across PHP versions/OSes) |
| flaky | timeout / idle timeout / `Timeout src/…`; localhost port / connection refused; `Could not set up/count/…`; filesystem timing (`false is true`); ordering/leftover state |
| real | **commit-wide breakage** (only for entries the rules below would leave unknown, and never for one with an owner, board or notes): every occurrence is in a job where ≥ `mass_failure_min_tests` (5; 0 = off) test methods (data sets folded) of ≥ 2 test classes failed with the same signature |
| unknown | seen on one feature/PR branch only (a branch outside `maintained_branches_regex` counts as one commit) |
| flaky | fails on ≥ 2 different commits at least `recurrence_min_hours` (48 h) apart |
| unknown | fails on ≥ 2 commits within 48 h (breakage or flake?); single occurrence, no signature |

Per-repository settings (scan.json `parser`): `series_min_runs` (3), `recurrence_min_hours` (48), `mass_failure_min_tests` (5),
`maintained_branches_regex` (default `^(main|master|\d+\.(\d+|x))$`; `maintained_branches` at the top level of scan.json also works).
Data: `collect --all-runs` lists every completed run (green included, no logs) into `allruns.jsonl` (commit it);
without it for a workflow/branch pair, series detection is off there and `all` prints a warning.
Run `collect --reruns` after every `collect`: the failed first attempts of runs that passed after a re-run enter the scan only through it, and they are where the flakes people re-run are. `collect --reruns` fetches the failed jobs of the earlier attempts of runs that passed after a re-run; it lists the green runs 7 days at a time, because the runs API returns at most 1000 results per query.

## Scan 2026-11-20..27
Push runs of the 3 workflows on 5.4, 6.4, 7.4, 8.1, 8.2, 8.3: 524 runs, 104 failed, 282 failed-job logs (MCP 5000-line tails); plus 11 failed Windows pull_request runs sampled (all UrlSanitizer). Summary: `SCAN-2026-11-27.md`. Ledger, signatures, fix tracking and `candidates/` were added with this scan; `fixed_by` was back-filled from the notes.

## Seed state (2026-11-21)
The tool was seeded from the MCP scan of push runs between 2026-11-07 and 2026-11-19. That covers 29 failed runs and 39 job logs, and gives 19 backlog entries: 10 flaky, 3 real, 6 unknown.
Open leads:
- `CurlHttpClientTest::testTimeoutOnDestruct` (7.4 Windows) has no issue.
- The AmpSql transport tests on Windows have no issue.
- Three AmpHttpClient tests are not covered by #68183/#68184.

## Candidates tab groups
`candidates` files every backlog entry under one `[group, subgroup]` of the board's Candidates tab (`board_group`; the `group` field of `candidates.json` and `others.json`), by its next action. First match wins:

| # | condition | group | next action |
|---|---|---|---|
| 1 | status `regressed` (`classify`: failed again in runs that contain the fix) | `regressed` / `again` | find why the fix did not hold |
| 2 | status `fixed` and still a candidate: a branch the fix does not reach (`fix_check.open_branches`, out-of-scope branches apart) | `regressed` / `open` | bring the fix to that branch |
| 3 | status `fixed` | `others` / `fixed` | none |
| 4 | a board record: its cause's (`causes.json` `board`), else the entry's own | `board` | the fix's record on the Fixes tab |
| 5 | a cause that `causes.json` holds | `analyzed` | start a fixer from the card (its `ticket` first where the analysis has a pre-fix gate) |
| 6 | kind `fatal` (the run ended early) | `others` / `premature` | none: no single test to blame |
| 7 | kind `unattributed` | `others` / `unattributed` | `resolve` |
| 8 | status `new` | `others` / `realsig` or `cisig` (class `real` or `infra`), else `todo` / `flakysig` (class `flaky`) or `unknown` | triage |
| 9 | status `not-flaky` or `wontfix`, or class `real` | `others` / `ruled` | none: ruled not flaky by a triage |
| 10 | class `infra` | `triaged` / `ci` | fix the environment, outside the tests |
| 11 | class `flaky` (a verdict with no cause, older than `annotate`'s rule) | `todo` / `nocause` | name its cause |
| 12 | the rest (class `unknown`): a watch | `triaged` / `inconclusive`, or `others` / `expired` when the watch expired | watch for a repeat |

A watch is an entry with status `triaged`, class `unknown` and no board record. It expires when none of its failures, out-of-scope branches apart, falls in the `WATCH_DAYS` (90) days before scan.json `until` (the end of the scan, so a rebuild on another day files it the same way; no `until`, no expiry): it then leaves the candidates. GitHub keeps job logs about that long (`PROTOCOL.md` section 0, log retention). `candidate_scopes` and `board_group` share these rules, so no fixer target sits in Others and the fixed entries a fix does not reach are the only candidates of status `fixed`.

## Causes
A cause groups the flaky entries one mechanism explains, so one fix covers them all and the fixer gate counts their failures together.
```bash
python3 flaky_scan.py --dir symfony cause tmpdir-race --title '…' --mechanism '…' --evidence 'triage: …' --evidence '…' --fix-idea '…'
python3 flaky_scan.py --dir symfony annotate 'testFoo#3afb12cd' --cause tmpdir-race     # '' removes it
python3 flaky_scan.py --dir symfony cause tmpdir-race --board fix-12                    # at Pick; '' removes it
python3 flaky_scan.py --dir symfony cause tmpdir-race --ticket '<ref>'                  # pre-fix gate met; '' removes it
python3 flaky_scan.py --dir symfony all
```
A slug is lowercase letters, digits and hyphens, 40 characters at most, and not shaped like a board id (`fix-12`, `ux-03`, `fix-02-sqlcommon`). `cause` edits only the options given (`--evidence` replaces the list), needs `--title` and `--mechanism` for a new slug and refuses a board record another cause holds. `--ticket` records the ticket that meets the analysis's pre-fix gate (`KNOWLEDGE.md` "This analysis"; the method checks nothing about it): the card shows it and the fixer prompt names it, and an analysis's page may hold "Start fixer" back until it is set. `annotate --cause` refuses an unknown slug, an entry with no flaky verdict (class `flaky` and a status other than `new` and `not-flaky`; `--status` and `--override` in the same call count) and an entry whose own board differs from the cause's. A cause's board wins over its members' own `board`; an entry with no cause and the same board joins the cause's card. Commit `causes.json` and `manual.json`.

## Candidates tab files
`groups.json` holds the cards (`cause_groups`): one per board record (id: the cause slug that holds it, else the record id) and one per cause with no record, with `board`, `group`, `title`, `mechanism`, `evidence`, `fix_idea`, `ticket`, `members` (entry ids), `entries`, `failures` (summed), `last_seen`, `branches` and `prompt` (the fixer start prompt from `fixer-prompt.md`, filled for a cause with no board record; empty otherwise). Members are the records of the `board` and `analyzed` groups only: a fixed or regressed entry leaves its card, and a card with no member is not written. Order: failures, then last failure.

`python3 flaky_scan.py board-files [<dir>…] [--out <dir>]` (no `--dir`) merges the three files of the given state dirs (default: every directory next to the script that holds `scan.json`, `selftest` excluded) into `--out` (default `out/board/` next to the script, git-ignored). Each record and card gets `dir` (the directory's name), each card's `id` becomes `card_id`, `<dir>/<id>` (a store dataset names each row's `id` after its document), records keep their `repo`. Copies of one `repo` + `test` + `sig` in several dirs (`symfony/` and `pr/`) become one record: `dir` is its primary copy (from the dir another inherits decisions from, else one a triage looked at, else the first given), in that copy's file, `dirs` lists every dir (primary first), `occurrences` is the sum, `first_seen`/`last_seen`/`branches` cover all copies, and `jobs` merges theirs (3 latest in `others.json`). Cards of one repo and one board record (or one cause slug) become one card with `dirs`, its members the union, its `failures` the merged records' occurrences, so the fixer gate counts push and PR runs together. Others of subgroup `others/realsig` (real-bug signatures, not fix targets) are not written as rows: the per-dir `others.json` keeps them, the merged one counts them. The fields no reader of the merged files uses are dropped: `branches`, `file`, `cause`, `kind` (`BOARD_DROPPED`). Every row gets `_id`, its database document name (first 16 hex characters of the sha1 of `dir` + `\x1f` + `test` + `\x1f` + `sig` for a record, so a record moving between candidates and others keeps it; of the `card_id` for a card), and `_h`, its content hash (first 12 hex characters of the sha1 of the row without `_id` and `_h`, as `json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=False)`); two rows with one `_id` stop it. Each merged file is a Dashboard file dataset, `{"meta": [{label, value}], "rows": [...]}`, one record per line. `meta` labels, values all text: `commit` (`git rev-parse HEAD` of this repository), `dirty` (`true` when a file under the scanned dirs differs from that commit, `unknown` when git cannot tell), `built` (UTC ISO time), `branch` (the branch checked out in this repository, empty when detached; the settings view copies it into the build document), `records` (the row count); `others.json` adds `realsig` (the total not written) and `realsig_by_dir` (JSON text: `[{"dir", "repo", "entries"}]`, dirs in the order given). A dir with a missing file stops it with the `all` command to run. It prints one line per file with its record count. Run `all` on each dir first.

`python3 flaky_scan.py board-ops plan --ref <branch> --writer <session id> --sync <file> --build <file> [--files <dir>] [--out <dir>] [--discard-answers]` (no `--dir`) turns the board files (`--files`, default `out/board/`) into the `db_write` calls that bring the board's database to them; `board-ops finish [--out <dir>]` writes the last calls. The database layout (one document per row, the index, the lock, the build document) is the contract with the board page, `PROTOCOL.md` section 0, "Candidates tab data". `plan`:
- checks the files: one build (same `commit` and `built` in the three `meta`), `commit` equal to `git rev-parse <branch>` in this repository, `dirty` `false`, every row's `_h` matching it;
- reads two saved `db_list` answers, `data/cd/sync` (`--sync`) and `data/cd/build` (`--build`), as the client shows them (a summary line, one document per line) or as a JSON array of documents; a document without its data or a second page stops it;
- refuses a database with no index document or no build document (initialise it from the board's settings view), a lock held by someone and not expired (another publication may be running: wait until its `expires`, list again), a build whose `shards` is not `CD_SHARDS` (the page and this script must spread `others` over the same shard count), a build whose `state` is not `done` under a free or expired lock (a publication was interrupted: re-initialise), and a collection that would hold more than 900 documents (`CD_MAX_DOCS`: a store dataset reads 1 000 at most);
- diffs each row's `_id` and `_h` against the index: a new row is a `set` with no `ifVersion`, a changed one a `set` with the index's version, a removed one a `delete` with it, a row that changes collection (candidates to others, or a shard change) a `delete` in the old one and a `set` in the new one; a row whose `_h` is the index's gets no op;
- writes `batch-NN.json` in `--out` (default `out/board-ops/`, emptied first; while it holds an `answer-NN.json`, a publication is under way and `plan` stops unless given `--discard-answers`, for one known to be abandoned), each a JSON array of ops for one `db_write`: 50 ops and 60 000 bytes of compact JSON at most (`CD_BATCH_OPS`, `CD_BATCH_BYTES`). `batch-01.json` holds only the lock (`holder` the writer, `expires` 15 minutes later) and the build document with `state: "publishing"`; every later call opens with an `update` of the lock carrying the version the session expects (each write raises a version by 1, a create gives 1: measured), so a lock another writer took in between refuses that call; and `plan.json`, what `finish` needs. It prints each batch's ops and bytes, and "then wait 2 s" after a batch of 10 ops or more. With no row to write and the same build in the database, it writes nothing.

`finish` reads `answer-NN.json` (the `db_write` answer of each batch, saved as is) and writes `final-NN.json`: the index document of each collection written, with the versions the answers give, and the build document with `state: "done"`; each call opens with the lock `update` as above, the last one releasing it (`holder` empty). A missing answer stops it with the batch to send; a refused batch 1 means nothing was written (list and plan again); a transient error (`CD_TRANSIENT`: `resource_exhausted`, `unavailable`, `deadline_exceeded`, `internal`) may hide a call that was written, so it says to send that batch once more and, when the resend is refused with `version_mismatch`, to read the lock: still held by the session, the first send was written (a `db_write` is all or nothing, and every call holds a write that makes the call itself stale), so save `{"landed": true}` as its answer; held by another writer (the page's lock write raises the version just as the first send would), the lock was lost: send nothing more, and the handover says the batch may or may not have been written, so the next publication may need a re-initialisation; `finish` then takes the versions the plan predicts for that call (each write raises a version by 1, a create gives 1); any other refusal of a later batch (another writer took the lock or changed a row) leaves the database out of step with its index: once the lock is free or expired, re-initialise from the board's settings view.

## Starting a fixer from a candidate
Only for candidates with 2 failures or more, summed over the cause group when the entry has one (its card's `failures`), or 1 failure plus a known pattern (`PATTERNS.md`, `KNOWLEDGE.md` section 6) or sibling fix. A cause card's prompt (`fixer-prompt.md`, filled by `candidates`) names the cause, its members and the Pick command `cause <slug> --board <id>`. The fixer follows the "Fixer protocol" in PROTOCOL.md section 1 and records results with `annotate`; it never edits the generated candidate files.

Candidate file names are `<component>--<method>--<sig>.md`; a name shared by several entries (same method and signature in sibling test classes) gets the test class (`<component>--<class>--<method>--<sig>.md`), then a 6-character hash of the entry id if still shared, and its `annotate` hint includes the class.

`scan.json` `candidate_min_branches` (default 0 = off; 2 in `pr/`, `ux/`, `ai/` and `maker-bundle/`): no candidate file for an entry whose test class + signature failed on fewer branches than that (PR runs: `<owner>:<head branch>`), never on a maintained branch and never in a run that passed on re-run, unless it is annotated. On PR runs these are the PR's own bugs (`pr/SCAN-2026-12-02.md`, Noise); the README header gives their count and BACKLOG.md keeps them. `pr/scan.json` `parser.real_patterns` also classifies the `ListenerIntrospectionInterface" not found` contracts mismatch (5,867 entries on 3 PR branches) as real. Signatures depend on the message, so a repeat with another message is a new entry: the same-test rule keeps both visible.

`scan.json` `inherit_decisions_from` (set in `pr/`: `"symfony"`): a sibling state directory of the same repository whose human decisions this one takes. An entry with no decision in its own `manual.json` (none of `status`, `classification_override`, `fixed_by`, `board`, `cause` off its default) takes those fields and `owner` from the sibling's `manual.json` entry of the same id (`<key>#<sig>`), when that one has a decision, and is marked `inherited_from` in `backlog.json` (`inherited` on the board records). Inherited fields are never written to this directory's `manual.json`; an `annotate` that changes one makes the whole decision this directory's own. The sibling's `causes.json` is read under this one's, so an inherited cause keeps its card; the sibling's `manual.json` is a stamp input (a triage there makes this dir stale) and `rebuild-check` copies it. So a signature triaged once in `symfony/` is not triaged again in `pr/`; triage `symfony/` first.
