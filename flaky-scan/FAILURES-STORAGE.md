# failures.jsonl storage: why every record is kept, and how to keep less (2026-12-12)

Study for the psalm/ first scan, whose `failures.jsonl` (90.7 MB, 164,352 records) is too large to commit.
Code references are to `flaky_scan.py` at 2fb71a3f (`claude/clfer-local`). Every figure below was measured on copies
of the state dirs in a scratch dir. Nothing in a state dir and no method file was changed.

## Summary

- `failures.jsonl` is the only committed copy of what the parser read: `cache/` is git-ignored. `parse` reads it back as
  its own input, and `classify` rebuilds every verdict from it with no previous backlog. Dropping records loses
  history for good.
- Most of the size is repetition, not information. Each record repeats its run fields (equal to `runs.jsonl` in
  every dir, one stale symfony record aside), its key, kind, section, component and excerpt (constant within an entry
  in 99% of entries). A lossless layout with one line per `key#sig` and job ids gives **psalm 90.7 → 14.1 MB, pr
  40.8 → 8.0 MB, symfony 9.1 → 1.5 MB**. It is plain sorted text, and it round-trips byte for byte to today's records
  on 9 of the 10 dirs; on symfony/ it corrects one record whose run fields are stale (`?`).
- Keeping only a verdict for real entries saves almost nothing over that: a verdict-only line per real entry is 10.9
  MB on psalm, because the 32,413 keys dominate. It also loses re-classification and `seen`.
- `data_set_in_key: false` on psalm is lossy in both directions: 32 of the 83 flaky methods disappear, 28 method
  signatures become false flaky, and 588 signatures vanish. It is also bigger than the lossless layout (26.6 MB).
- **Recommendation:** switch `failures.jsonl` to the lossless per-entry layout (method change, patch to the user),
  keep `data_set_in_key: true` for psalm, and keep every real record. Then commit psalm/ (about 14 MB).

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

| dir | records | v1 (today) | v1 gzip | B: lossless per-entry layout | B gzip |
|---|---|---|---|---|---|
| psalm | 164,352 | 90.69 MB | 2.77 MB | **14.14 MB** | 0.85 MB |
| pr | 70,326 | 40.76 MB | 1.60 MB | **7.96 MB** | 0.34 MB |
| symfony | 17,165 | 9.13 MB | 0.26 MB | 1.47 MB | 0.10 MB |
| ux | 4,409 | 2.46 MB | 0.09 MB | 0.48 MB | 0.05 MB |
| ai | 3,741 | 2.13 MB | 0.04 MB | 0.27 MB | 0.01 MB |
| livewire, maker-bundle, guzzle, phpspreadsheet, laravel | 318–2,330 | 0.17–1.25 MB | ≤ 0.05 MB | 0.05–0.18 MB | ≤ 0.03 MB |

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

### B. Lossless per-entry layout (recommended)
One line per job (`{"job": id, "run": run_id, "name": job name}`), then one line per `key#sig`:
`{"key", "sig", "kind", "section", "component", "excerpt", "j": [job ids], "var": [[{fields that differ}, [job ids]], …]}`.
The run fields (`branch, workflow, event, sha, date, base`) come from `runs.jsonl`, which `write_ledger` writes for
every run that has a record. 0 records disagree with it in 9 of the 10 dirs. The exception is symfony run
46007483567: its one record still has `branch "?"`, `date ""` (the pre-2026-11-30 bug), and runs.jsonl has `8.2`,
`2026-11-27`. Migration fixes that record.
- Prototype round trip (`v2_roundtrip.py` in the shared notes folder): records → layout → records is byte-identical
  on ai, guzzle, laravel, livewire, maker-bundle, phpspreadsheet, ux, pr and psalm. On symfony it differs only by that
  one record.
- Keeps everything: occurrences of every entry, excerpts that differ, so classify, `seen`, carry-over and
  `rebuild-check` work unchanged once a loader expands the file into today's records in memory. Still plain sorted
  text: diff, grep and the merge-then-reparse rule keep working. A new run adds a few job lines and appends job ids
  to entry lines.
- Variant B': one line per (method, sig, excerpt, job set) listing its data sets. Psalm drops to 6.2 MB because one
  breaking PR fails hundreds of data cases in the same jobs. pr rises to 8.8 MB (no data sets; the per-record
  component splits lines), so B' would only make sense as an option for `data_set_in_key` dirs.
- Cost: a loader and a writer in `flaky_scan.py` (see migration), and `rebuild-check --from-cache` must diff the
  expanded records, not file lines.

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

### What keeps `rebuild-check` meaningful
It stays a real check only if the committed input holds every occurrence of every entry, as A, B and F do. Then
"parse (no cache) + classify gives `out/backlog.json`" still covers real entries. D and E turn it into "the stored
verdict equals itself" for the entries they compress.

## 4. Recommendation and migration

**Do B. Keep `data_set_in_key: true` on psalm. Keep every real record.** B meets the user's two goals without a
trade-off. The data flaky fixes need (records of flaky/unknown entries, all excerpts) stays as it is. The fact that
every other failure was classified not flaky stays re-derivable, not just recorded: the occurrences that decided it are
kept, so a later run can still overturn it, as 7 psalm verdicts did. It is also smaller than any lossy option (psalm
14 MB, versus 17 MB for D and 27 MB for `data_set_in_key: false`). If psalm or pr ever goes past about 40 MB in B,
add F (shards) on top, not compression.

Migration (method change: delivered as a patch on a branch, never pushed by a session):
1. **Method.** In `flaky_scan.py`, add `load_failures(dir)` and `write_failures(dir, records)`:
   - `load_failures` reads both layouts: a line with `"j"` is an entry line, a line with `"job"` and no `"key"` is
     the job table, anything else is a v1 record. It expands to today's records, with run fields from `runs.jsonl`,
     sorted as now.
   - `write_failures` writes B. Use them in `cmd_parse` (old records, l. 1418; write, l. 1435), `cmd_classify`
     (l. 1781), `cmd_resolve` (l. 2140) and `cmd_rebuild_check` (l. 3473).
   - `rebuild_diff --from-cache` compares expanded record lines, not file lines.
   - `write_ledger` already runs after the records are built, so `runs.jsonl` holds every run before the file is
     written.
   - `selftest`: fixtures that write v1 records keep working through the dual loader. Add a round-trip case
     (v1 → B → v1 identical, including a `var` entry and a record whose run is missing from `runs.jsonl`, which must
     fail loudly).
   - README "Files" and the determinism contract describe the layout. PROTOCOL.md's "never read a whole
     `failures.jsonl`" still applies.
2. **Each state dir**, smallest first, then symfony, pr, psalm: save `out/backlog.json`, run `parse` (rewrites in B),
   `classify`, and check `out/backlog.json` is byte-identical. symfony is the one expected difference: run
   46007483567 gets its real branch and date. Run `rebuild-check` (and `--from-cache` where `cache/` exists), then
   commit the dir's `failures.jsonl` alone, one commit per dir.
3. **psalm/**: commit its `failures.jsonl` for the first time, in B (about 14 MB), with `runs.jsonl` and the rest of
   the scan.
4. **Coordination**: a dir whose `failures.jsonl` is rewritten conflicts with any in-flight branch that touches it.
   Migrate a dir only when its coordinator says no collect or parse is in flight, as in MIGRATION-PLAN's gate.
   Another session is editing `collect` in `flaky_scan.py` (8bbd3f33, f25d72b0): base the patch on their tip.

## Method of measurement (scripts in the shared notes folder)
- Field shares, class split, mass jobs, gzip: `stats.py`. Layout B and its round trip on all 10 dirs: `v2_roundtrip.py`.
  B' size: `norm2.py`. D sizes: `agg.py`.
- `data_set_in_key: false`: full re-parse of psalm's 17,790 cached logs in a scratch dir (logs symlinked read-only,
  own empty `cache/parse/`), with `scan.json` `parser.data_set_in_key` set to false, then `all`. The control run with
  `true` gives the same 164,352 records.
- Frozen-verdict test: failures/runs/allruns filtered to `date <= cut` (psalm 2026-11-12, pr 2026-11-01), classify,
  compare with the full classify.
- Real records dropped: failures.jsonl filtered to non-real entries (by the full classify), classify again, compare.
