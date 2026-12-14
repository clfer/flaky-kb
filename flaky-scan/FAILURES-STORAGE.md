# failures.jsonl storage: why every record is kept, and how it is written (2026-12-12, layout built 2026-12-14)

Study for the psalm/ first scan, whose `failures.jsonl` (90.7 MB, 164,352 records) is too large to commit, weighing
three things: keeping every failure, the size of the repository, and what a session spends to use the data.
Line numbers are those of `flaky_scan.py` at 2fb71a3f (`claude/clfer-local`), before the layout change. Every figure
was measured on copies of the state dirs in a scratch dir.

## Summary

- `failures.jsonl` is the only committed copy of what the parser read: `cache/` is git-ignored. `parse` reads it back as
  its own input, and `classify` rebuilds every verdict from it with no previous backlog. Dropping records loses
  history for good.
- Most of the size is repetition, not information. Each record repeats its run fields (equal to `runs.jsonl` in
  every dir, one stale symfony record aside), its key, kind, section, component and excerpt (constant within an entry
  in 99% of entries). The layout now written (section 3B) holds each failure once, with the ids of its jobs: **pr
  40.8 → 8.9 MB, symfony 9.1 → 1.7 MB**, psalm about 14 MB (prototype figure: its file is not on this machine). It
  is plain sorted text and gives back the same records byte for byte on the nine committed dirs; on symfony/ it
  corrects one record whose run fields were stale (`?`).
- It also costs less to use (section 3H): a `grep` of one entry returns a median 423 bytes on pr, against 1,258
  before, and at most 14 kB against 168 kB. Its lines name jobs by id only, so `seen --occurrences` prints the
  branch, commit and date of an entry's latest occurrences.
- Keeping only a verdict for real entries saves almost nothing over that: a verdict-only line per real entry is 10.9
  MB on psalm, because the 32,413 keys dominate. It also loses re-classification and `seen`.
- `data_set_in_key: false` on psalm is lossy in both directions: 32 of the 83 flaky methods disappear, 28 method
  signatures become false flaky, and 588 signatures vanish. It is also bigger than the lossless layout (26.6 MB).
- **State:** `flaky_scan.py` writes the layout of section 3B and still reads the old one; the nine committed dirs
  are rewritten. psalm keeps `data_set_in_key: true` and every real record; its `failures.jsonl` is still to be
  rewritten and committed from the machine that holds it (section 4).

## 0. Why the full list is kept

1. **It is parse's own input.** `cmd_parse` (l. 1371) re-reads the previous `failures.jsonl` and keeps every record
   of a job whose log is not in this `cache/` (l. 1418-1428). It also keeps the attributed records of a job that now
   parses as `UNATTRIBUTED` only. A session without `cache/` (cloud, another machine) therefore keeps every job ever
   parsed. If the committed file loses a record, the next parse cannot bring it back unless that log is cached
   again (logs expire: 18 psalm jobs were already HTTP 410).
2. **`classify` reads no previous backlog** (MIGRATION-PLAN phase 2.4). Every verdict is recomputed from the records,
   plus `runs.jsonl`, `allruns.jsonl` and `manual.json`. `manual.json` holds only the human fields, so "this entry is
   real" exists only as the result of re-running the rules on its occurrences.
3. **The rules look across entries.** `RunContext.__init__` builds two contexts from all records. `unsure_jobs`
   (l. 1668) holds the jobs stopped by a non-test record, which series detection treats as neutral. `mass` (l. 1705)
   counts the distinct methods and classes per (job, sig), for the commit-wide-breakage rule. Real records feed both
   contexts.
4. **`rebuild-check`** promises that the committed inputs alone rebuild `out/backlog.json`, and `--from-cache` that
   they equal what today's parser reads in the logs (l. 3421). Both compare against the full record set.

## 1. Who needs per-(failure, job) records, and who only needs aggregates

| consumer | what it reads | needs per record? |
|---|---|---|
| `parse` carry-over (l. 1418-1430), `resolve_cut_names` (l. 1238: earlier key per job) | whole records | **yes**, every entry |
| `classify` → `classify()` (l. 1503) | per occurrence: `run_id, job_id, job, branch, workflow, event, sha, date, excerpt, base` (l. 1795). Same-commit rule: jobs per sha. Majority rule: per commit. Series: run order per (workflow, branch[, job]). Recurrence: times. Single branch. `text` = key + every excerpt for `REAL_PATTERNS`/`FLAKY_PATTERNS` (l. 1526, 1569) | **yes**, every entry, real included: real entries can turn flaky (section 3D) |
| `RunContext` `unsure_jobs`, `mass` | records of other entries in the same run / (job, sig) | per-job aggregates would do: run → job names with a non-test record; (job, sig) → method and class counts |
| `fix_check` (l. 1621) | occurrence sha, branch, base, run_id | yes, but only for entries with `fixed_by` |
| `seen --run/--job` (l. 2353) | occurrences of **every** entry | yes: it answers "which entries did this run produce?", real ones too |
| `resolve` (l. 2138) | job meta (run, branch, workflow, job, base) of `UNATTRIBUTED` jobs | per job only |
| `report` (BACKLOG.md, l. 2009) | counts, branches, jobs, first excerpt, runs per entry | aggregates + a few runs |
| `candidates` files + `candidates.json` (l. 2688) | full runs table | yes, but only flaky/unknown entries (psalm: 7,026 records, 3.9 MB) |
| `others.json` (l. 2812-2832) | per other entry: count, branches, first/last seen, the 3 latest jobs with excerpt | aggregates + 3 jobs |
| `single_branch_noise` (l. 2572) | branches and run ids of candidate items | aggregates |
| `link` → `search_terms` (l. 1846) | first excerpt | one excerpt per entry |
| `board-files`, `board-ops` | `out/candidates/*.json` only | no |
| `inherit_decisions_from` (`sibling_dir` l. 170, `load_causes` l. 185; classify reads the sibling's manual.json at l. 1792) | the sibling's `manual.json` and `causes.json` only | no |
| `rebuild-check` (l. 3421) | copies the file; `--from-cache` diffs record lines | yes (or the same set, expanded) |

So: parse, classify (every entry), `seen`, and `rebuild-check --from-cache` need the occurrence list
**(job_id → run_id) of every entry**. The report, board, `link` and `others.json` need only aggregates. No consumer
needs the run fields, kind, section, component or excerpt repeated in each record: run fields come from `runs.jsonl`,
and the rest is constant per entry except in a few entries (psalm: the excerpt varies in 427 of 35,987 entries; pr: the
component varies in 2,627 and the section in 6).

## 2. Is `data_set_in_key: false` lossy? Yes: measured on psalm

Method: all 17,790 cached psalm logs re-parsed twice from scratch in scratch copies, once as committed
(`data_set_in_key: true`) and once with `false`, then `all`. The `true` re-parse is byte-identical to the uncommitted
`failures.jsonl` (164,352 records).

| | `true` (as is) | `false` |
|---|---|---|
| records / size | 164,352 / 90.7 MB | 51,670 / 26.6 MB |
| entries | 35,987 (197 flaky, 3,376 unknown, 32,413 real) | 5,368 (90 flaky, 1,170 unknown, 4,107 real) |
| flaky test methods | 83 | 55 (51 shared, **32 lost**, 4 new) |
| candidate files | 825 (2,658 single-branch noise) | 252 (918) |
| cold `all` | 509 s, 0.64 GB | 480 s, 0.49 GB |

(The brief's "about 64,900 records" counts distinct (job, method, sig). Parse de-duplicates per job on (key, kind),
l. 1284, so the real figure is 51,670.)

How it loses:
1. **Signatures dropped per job.** With the data set out of the key, parse keeps one record per (job, method, kind):
   the first in the log. In 4,153 of the 51,670 (job, method) pairs, data cases failed with more than one signature,
   and every signature after the first is dropped. **588 method#sig pairs vanish entirely**: 18 flaky entries, 557
   unknown, 244 real under `true`. Examples: `AssertAnnotationTest::testValidCode#1e7e8a19`,
   `CallableTest::testInvalidCode#81fde485`.
2. **Classification per method mixes unrelated data cases.** One entry gets the union of every data case's
   occurrences. Comparing the 5,368 method#sig groups present in both runs:
   - flaky data cases **masked as real**: 69 groups with a flaky data case end real, e.g.
     `TemporaryUpdateTest::testErrorFix#05bf8b82` (2 flaky + 30 unknown cases). A breaking PR that fails other data
     cases of the same method in 6 jobs of one commit triggers "fails in 6 jobs of the same commit".
   - real breakages **turned flaky**: 28 groups (22 all-real, 4 all-unknown, 2 mixed) end flaky. E.g.
     `CapabilitiesTest::testInvalidCode#8b76bc76`: each data case broke on one PR, and merged they read "fails
     intermittently on 10 unrelated commits over 4 days". `InternalCallMapHandlerTest::testCallMapCompliesWithReflection#f2d7315b`:
     38 commits.
   - 108 all-real groups become unknown.
3. **Candidate files** shrink from 825 to 252, partly by losing real targets (above) and partly by adding false ones.
   A fixer could not tell from the file which data case failed: the key and the excerpt hold only the first one per job.
4. **Size** is not the answer either: 26.6 MB under `false` vs 14.1 MB for the lossless layout under `true` (section 3B).

The only place where `false` would be right is psalm's mass breakage (one PR, hundreds of data cases). The
`mass_failure_min_tests` rule already folds data sets for that (`method_of`, l. 1642) without changing the key.

## 3. Options, measured

Baseline sizes (`failures.jsonl` as committed or, for psalm, as parsed):

| dir | records | v1 (one line per record) | v1 gzip | B as written (section 3B) | B prototype with `var`, gzip |
|---|---|---|---|---|---|
| psalm | 164,352 | 90.69 MB | 2.77 MB | not measured: file not on this machine (prototype with `var`: 14.14 MB) | 0.85 MB |
| pr | 70,326 | 40.76 MB | 1.60 MB | **8.89 MB** | 0.34 MB |
| symfony | 17,165 | 9.13 MB | 0.26 MB | 1.65 MB | 0.10 MB |
| ux | 4,409 | 2.46 MB | 0.09 MB | 0.56 MB | 0.05 MB |
| ai | 3,741 | 2.13 MB | 0.04 MB | 0.33 MB | 0.01 MB |
| livewire, maker-bundle, guzzle, phpspreadsheet, laravel | 318–2,330 | 0.17–1.25 MB | ≤ 0.05 MB | 0.06–0.21 MB | ≤ 0.03 MB |

Where psalm's bytes go today: excerpt 29%, key 18%, branch 8%, job 5%, then 3–4% for each of event, job_id, run_id,
workflow, date, section, sha, component, sig, base and kind. 157,326 of the 164,352 records (96%, 86.8 MB) belong to
real entries; on pr it is 67,994 of 70,326 (97%, 39.5 MB).

Git's own storage is not the problem. pr/failures.jsonl has 4 versions in history, 166.6 MB raw and **2.9 MB packed**
(symfony: 5 versions, 43.3 → 0.6 MB). The limits are GitHub's per-file cap (warning over 50 MB, refusal over 100 MB),
the working tree, `git diff`/merge on a 90 MB file, and load time (`classify` takes 17 s and 0.65 GB on psalm).

### A. Compress the same file (`failures.jsonl.gz`)
- psalm 2.8 MB, pr 1.6 MB. Code change: `open` → `gzip.open` in four places.
- Breaks: the file becomes binary. No readable diff. No `grep` (PROTOCOL.md says to grep it, never read it). **No
  merge**: README "on a conflict in failures.jsonl, re-run parse" works because parse reads one side's text and keeps
  its records. With a binary conflict one side is taken whole, and the other side's records of jobs missing from that
  `cache/` are lost. gzip output also depends on the zlib version and level, so the determinism contract would have
  to say which. Little gain in history, where git already compresses (above).

### B. Each failure once, with its job ids (built)
Two kinds of line in `failures.jsonl`, both plain JSON, sorted:
- a failure line, `{"key", "sig", "kind", "section", "component", "excerpt", "jobs": [job ids]}`, one per distinct
  set of those six fields. The same `key#sig` with another excerpt or component is another line (psalm: the excerpt
  varies in 427 of 35,987 entries; pr: 21,067 lines for 17,913 entries);
- a job line, `{"job_id", "run_id", "job"}`, one per job.

A record is a failure line, the line of one of its jobs, and the run fields (`branch, workflow, event, sha, date,
base`) of that job's run in `runs.jsonl`, which `write_ledger` writes for every run that has a record.
- Nothing is dropped silently: `parse` stops when a record knows a run field value that `runs.jsonl` does not hold,
  and every reader stops on a job with no job line or a run missing from `runs.jsonl`. 0 records disagree with
  `runs.jsonl` in the committed dirs, except the record of symfony run 46007483567, which had `branch "?"`,
  `date ""` (the pre-2026-11-30 bug) where `runs.jsonl` has `8.2`, `2026-11-27`: an unknown value takes the run's.
- Same records: `parse` without a cache on a copy of each of the nine committed dirs gives the same records, the
  same `out/backlog.json`, an unchanged `runs.jsonl`, the same file on a second run and `rebuild-check` identical;
  on symfony the one record above and its entry change.
- Readers are unchanged: `load_failures` gives parse, classify, resolve and `rebuild-check` today's records in
  memory. `rebuild-check --from-cache` compares records, not file lines.
- Still plain sorted text: diff and grep work. A new run adds a few job lines and adds job ids to failure lines, so
  two branches that scan the same dir now conflict on the lines of the failures they share, where whole records
  merged side by side. The rule is unchanged and tested: keep the lines of both sides, run `parse`, which joins them.
- Variant with the differing fields nested under `"var"` on one line per `key#sig` (the study's prototype): 10%
  smaller (pr 8.06 MB, symfony 1.51 MB) for a format that needs a merge rule per field. Not built.
- Variant B': one line per (method, sig, excerpt, job set) listing its data sets. Psalm drops to 6.2 MB because one
  breaking PR fails hundreds of data cases in the same jobs. pr rises to 8.8 MB (no data sets; the per-record
  component splits lines), so B' would only make sense as an option for `data_set_in_key` dirs. Not built: psalm is
  under the 50 MB warning without it.

### C. Excerpts once per signature, nothing else
- Excerpts are 29% of psalm, so this alone gives about 66 MB: still over 50 MB. It is a subset of B (B stores the
  excerpt once per entry, with variants).

### D. Aggregates for entries settled real, full records for flaky/unknown
- Records of non-real entries: psalm 7,026 records, 3.9 MB; pr 2,332, 1.3 MB.
- Aggregate for real entries, one line each with key#sig, kind, reason, count, first and last date, and branches
  (5 + count): psalm 10.9 MB, pr 6.5 MB. **With the job ids, which re-classification needs: psalm 13.4 MB, pr 7.6 MB.**
  So D costs about as much as B (psalm 3.9 + 13.4 = 17.3 MB vs 14.1 MB) and is lossy.
- What it breaks:
  - **Re-classification.** Psalm classified with data up to 2026-11-12, then with all data to 2026-12-12: of the
    31,094 entries real at the cut, 49 got new occurrences and **7 turned flaky**, all through
    `same_commit_rule: majority` (e.g. `FileReferenceTest::testReferencedMethods@getClassReferences#263da791`: "6 jobs
    of the same commit" became "2 unrelated commits over 51 days"). pr, cut at 2026-11-01: 819 real entries got new
    occurrences and none flipped. A frozen verdict misses those flips, unless the aggregate keeps every occurrence's
    job, sha, branch and time, which is B under another name.
  - **Context of the other entries.** Dropping every real record and re-classifying psalm and pr changed **0**
    remaining verdicts today. But `mass` (per (job, sig) method counts) and `unsure_jobs` lose their inputs, so a
    later run can be classified differently. D would have to store those per-job aggregates too.
  - `seen --run/--job` no longer names the real entries of a run. `parse` carry-over and
    `rebuild-check --from-cache` no longer see the real records, so a parser change cannot be checked against them.
    `rebuild-check` checks real entries only against their stored verdict, i.e. not at all.
  - `manual.json` ids on real entries: psalm 7, **pr 820**, which would point at aggregate lines.

### E. Cap the records of mass-failure jobs
- Jobs with 100 or more records: psalm 137 of 17,790 jobs hold 69,996 records (43%); pr 137 of 4,849 jobs hold 54,274
  (77%). At 500 or more: psalm 53 jobs, 31%; pr 29 jobs, 49%.
- Breaks: those jobs are where the `mass_failure_min_tests` rule reads its counts, so the counts must be stored
  anyway. Entries whose occurrences fall past the cap lose them, and so do their classification and `seen`. Which
  records survive the cap depends on the order of the log. Saves at most 43% on psalm (about 52 MB left), less than B.

### F. Shards (MIGRATION-PLAN phase 4, deferred then because pr was 38 MB)
- `failures/NN.jsonl` by key hash. Lossless, same record format, each file kept under 50 MB. The total is unchanged
  (psalm 90.7 MB in the working tree, and every scan rewrites many shards), and it grows with the window. Fine as a
  fallback for B if one dir ever exceeds 50 MB in layout B.

### G. Git LFS, or the file outside the repository
- LFS: GitHub bills LFS storage and bandwidth per account. Every cloud session would need `git lfs` and LFS
  downloads, and LFS files cannot be merged either (same problem as A).
- Outside the repository: breaks the core rule that a session with no `cache/` rebuilds the backlog from committed
  files alone (README "Files", PROTOCOL.md "Scan data"). `rebuild-check` in the cloud would have nothing to check.

### H. What a session spends to use the data
Sessions are told never to read the file whole (PROTOCOL.md), so the cost is what a lookup returns.

| lookup | one line per record | B |
|---|---|---|
| `grep` of one entry, pr (17,913 entries) | median 1,258 bytes, p99 19,694, max 168,524 | median 423, p99 1,059, max 14,081 |
| `grep` of one entry, symfony (2,773 entries) | median 2,532 bytes, p99 20,256, max 77,436 | median 471, p99 1,083, max 6,841 |
| what a hit shows | branch, commit, date and job name of every occurrence | the failure and its job ids |
| `seen --key/--run/--job`, `out/`, the candidate files, the board | same output | same output |

- No failure line is over 10 kB in the nine committed dirs; 11 are over 2 kB, the longest 5,849 bytes (guzzle).
  psalm's lines are not measured.
- The branch, commit and date of an occurrence are no longer on the line a `grep` returns. `seen --occurrences N`
  prints them for the N latest occurrences of each hit, one short line each, from `out/backlog.json`.
- The other options do not read cheaper: A is binary (every lookup goes through `zcat`), D answers for a real entry
  with its aggregate only, E drops occurrences, F and G return today's whole records.

### What keeps `rebuild-check` meaningful
It stays a real check only if the committed input holds every occurrence of every entry, as A, B and F do. Then
"parse (no cache) + classify gives `out/backlog.json`" still covers real entries. D and E turn it into "the stored
verdict equals itself" for the entries they compress.

## 4. What is left

B meets the three goals without a trade-off between them: every record of every entry is kept, so a verdict can
still be overturned by a later run (as 7 psalm verdicts were); the file is smaller than any lossy option (psalm about
14 MB, against 17 MB for D and 27 MB for `data_set_in_key: false`); and a lookup returns less. If a dir ever goes
past about 40 MB in B, add F (shards) on top, not compression.

1. **psalm/**, on the machine that holds its `failures.jsonl` and `cache/`, with the method that writes B:
   `python3 flaky_scan.py --dir psalm all`, then `rebuild-check --from-cache`. Check that `out/backlog.json` is the
   one from before the rewrite, then commit `failures.jsonl` for the first time with `runs.jsonl` and the rest of the
   scan.
2. **Any other branch that touches a `failures.jsonl`**: after merging, keep the lines of both sides on a conflict
   and run `parse` in that dir.

## Method of measurement (scripts in the shared notes folder)
- Field shares, class split, mass jobs, gzip: `stats.py`. Prototype of B with `var` and its round trip on all 10
  dirs: `v2_roundtrip.py`. B' size: `norm2.py`. D sizes: `agg.py`.
- B as written, and section 3H: each committed dir copied with its inputs, `classify`, `parse`, `classify`, `parse`,
  `rebuild-check`, comparing the records (`load_failures`), `out/backlog.json`, `runs.jsonl` and the file of the two
  parses. Lookup sizes: bytes of the lines of each `key#sig`, in the old file and in the new one.
- `data_set_in_key: false`: full re-parse of psalm's 17,790 cached logs in a scratch dir (logs symlinked read-only,
  own empty `cache/parse/`), with `scan.json` `parser.data_set_in_key` set to false, then `all`. The control run with
  `true` gives the same 164,352 records.
- Frozen-verdict test: failures/runs/allruns filtered to `date <= cut` (psalm 2026-11-12, pr 2026-11-01), classify,
  compare with the full classify.
- Real records dropped: failures.jsonl filtered to non-real entries (by the full classify), classify again, compare.
