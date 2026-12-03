# flaky-kb layout migration plan (v2, after the migration-plan review: GO-WITH-CHANGES, 11 findings taken)

Target (agreed by the user 2026-12-03): inputs + `manual.json` committed; derived files (backlog.json, BACKLOG.md,
candidates/) in git-ignored `<dir>/out/`; root scan moved to `flaky-scan/symfony/`; `--dir` required; long
investigation notes in `repro/<slug>/README.md`; §6 rows keep 3 cells, shorter text + link.

**Status: CLOSED (2026-12-03).** Every phase is on `main`, one commit each, independent review GREEN: 0a 76d1eb2,
0b a95cad8, 0c 3949742, 1 b61a8cd, 2 a7e7df6, 3 2e46943, 4 d2e44df; item 2.6 (`--filter=blob:none` clone line) 2e9a946.
Phase 2.4 done: `classify` reads no previous backlog (no backlog.json import left). Phase 4 shards not needed: after
dropping `raw`, pr/failures.jsonl is 38 MB (< 80 MB). The open decisions below were settled by the user (gates and
the phase-2 pause handled at the time; clone line adopted). Ongoing rules now live in KNOWLEDGE.md: §6 row format and
"shorten a long row only when you next edit it" (§6 intro), `repro/<slug>/README.md` notes (§1 step 8), ownership (§0).
Kept as history; do not reopen: new layout work starts a new plan.

## Rules for every phase
- One phase step = one commit on `main`, built from a fresh `origin/main`, reviewed by an independent subagent.
- Gate: the coordinator of every stack whose files the commit touches says no fixer is mid-push
  (symfony coordinator for root/pr/ai; ux and maker-bundle coordinators for theirs; the user pauses all 3 for phase 2).
- Generated files are never rebased: on a rejected push, re-run the generator on the new main, then push.
- Rollback = `git revert` of that commit. Every step ends with `selftest` green and `rebuild-check` as stated.

## Phase 0 — make the backlog rebuildable
**0a (first commit: read-only, no output change).** `rebuild-check --dir X`: copy failures/runs/allruns.jsonl,
scan.json (and manual.json once it exists) into an empty temp dir; run parse (no cache) + classify, without `--repo`
and without a previous backlog; compare backlog.json byte for byte with the committed one; print the differing ids.
`link`, `backfill`, `--repo` never run in it. Until phase 1, the comparison leaves out MANUAL_FIELDS, `links` and `fix_check`
(not rebuildable without manual.json); phase 1 switches it to a full byte-for-byte compare. Selftest cases: rebuild-check on a small fixture; parse carry-over (below,
expected to fail until 0b lands → add it with 0b). Expected today: identical in pr, ux, ai, maker-bundle; root differs
(10 occurrences in 5 entries, plus `component` carried over from backlog.json in 3; measured: 8 entries) and pr differs by the pending reclassification only after 0c.
**0b (root only, symfony gate).** Parse uses only the old failures.jsonl (no backlog.json read at :785): for a job,
drop an UNATTRIBUTED record when the same job has attributed records. Restore the 10 root occurrences as failures.jsonl
records built from each occurrence + the entry's kind and component (`section: "restored"`). Root rebuild-check identical.
Selftest: carry-over case.
**0c (all stacks gate).** The 2 pending commits (9f21a91, b7d51af, not on main; ask the user for the branch) as code + config (unique candidate names,
`candidate_min_branches`, pr `real_patterns`) PLUS classify/report/candidates regenerated (no parse, no `--repo`) for
the 5 dirs on a fresh main, in one commit. Fixer safety checked: 0 annotated entries reclassified; fix-39/fix-40 entries
stay flaky with the same candidate names. Without the regeneration, the next fixer's `all` would commit it under a fix-NN message.

## Phase 1 — manual.json as a shadow (backlog.json still committed)
1. `manual.json` per dir (jdump: sorted, one field per line): MANUAL_FIELDS + `links` + `fix_check.regressed_runs`
   (open_branches is recomputed). No key/kind/classification/reason: after 0b every entry has records;
   a manual id with no records is a rebuild-check error.
2. `annotate`, `link`, `backfill`, `classify --repo` write BOTH manual.json and backlog.json.
3. `classify` reads failures.jsonl + manual.json, no previous backlog; it imports and prints any manual-field difference
   found in the committed backlog.json (backlog.json wins: only an old script can create one).
4. `--notes` stays "replace"; new `--append-notes` adds a dated line.
5. Selftest: annotate → manual.json → classify round trip; import of a backlog.json-only edit.

## Phase 2 — untrack, move, docs (all 3 stacks paused by the user)
1. Move list (`git mv` root → `flaky-scan/symfony/`): inputs runs/allruns/failures.jsonl, scan.json; manual
   manual.json; reports SCAN-*.md, TRIAGE-90d.md, RESOLVE.md, resolve.json (committed, not derived); collect90.sh
   paths and `--dir`. Untracked `cache/` → `symfony/cache/` in sessions that have one.
2. `git rm --cached` backlog.json, BACKLOG.md, candidates/ in every dir; `.gitignore` both `flaky-scan/*/out/` and the
   old derived paths (so a rebase conflict resolved with `git add` can't re-track them).
3. Guards: `--dir` required and must contain scan.json (main() creates any dir today, :1918); the script refuses when a
   legacy `<dir>/backlog.json` exists and prints the fix (`git rm --cached`, re-run annotate); `out/` stamped with a hash
   of the inputs, re-classified when it differs; selftest fails if `git ls-files` lists a derived file;
   `selftest/cases.json` "phpunit-symfony": "." → "symfony".
4. Remove the phase-1 backlog.json import once rebuild-check shows 0 differences.
5. Docs: KNOWLEDGE.md banner at the top ("layout changed on <date>: run `flaky_scan.py --dir X all`, read
   `head -60 X/out/candidates/README.md`"), §0 scan data, §1 step 1 + gate, reviewer brief; flaky-scan/README.md
   (17 calls without --dir); grep board handovers for `flaky-scan/` paths and fix them.
   Not affected (checked): env/setup-common.sh, board-refresh skill, board/pr_status.py, checklists, scheduled tasks.
6. Clone size: untracking stops growth only. Proposal for the user (their CLAUDE.md): clone with `--filter=blob:none`.
   No history rewrite (needs a force-push beyond §0).

## Phase 3 — notes and §6
Template `repro/<slug>/README.md`; the candidate brief links the note and the matching §6 row instead of pasting rows.
Shrink §6 rows (keep 3 cells, backticked signature in cell 0, kb_patterns :1469) only when a row is next edited or
inside a gate window: a bulk rewrite conflicts with fixers' daily §6 edits.

## Phase 4 — size
Drop `raw` (8.2 of pr's 47 MB; update selftest expected files). Monthly shards only near 80 MB, with an undated shard.

## Doc gaps folded into phase 2 docs
- flaky-scan/README.md out_of_scope ["5.4"] vs scan.json 5.4 + 6.4 → align.
- CONTRIBUTING-CHECKLIST.md "orchestrator" → "symfony coordinator".
- Ownership (agreed by the user 2026-12-03), one line each in KNOWLEDGE.md §0: pr/ and ai/ → symfony coordinator;
  CI-helper scan output → committed by the session that started the helper; `fix-NN` records and `ci-failed` checks →
  stack coordinator; §7 fix log + `annotate --fixed-by`/`backfill` after a merge → coordinator, after the board refresh.

## Decisions asked of the user (settled; history)
- 0c and phase 2 gates: who confirms for ux and maker-bundle (their coordinators, if running), and the pause for phase 2.
- `--filter=blob:none` in the clone line of their CLAUDE.md.
