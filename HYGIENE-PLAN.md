# Hygiene cleanup: working copy of the approved plan

Temporary file: deleted in the last commit before landing. Plan approved by the user on 2026-12-18.

## Resume here
- Branch `hygiene-2026-12` (pushed to `origin`), worktree `.claude/worktrees/hygiene-2026-12`, base commit `84bfeb4b449d02330672dea5349929217cb6851f` (`origin/main`). `main` is untouched until landing.
- To continue: in the worktree (if it is gone: `git worktree add .claude/worktrees/hygiene-2026-12 hygiene-2026-12`), run `git status` and look for a half-done step, `git fetch origin && git rebase origin/main`, carry over any new edit to a file that was split or moved, then go on from the first unticked item.
- After each commit: tick the item in the same commit, then push the branch (after a rebase: `--force-with-lease`, this branch only).
- Commits are unsigned and carry no `Claude-Session:` line. Each is wholly method [M] or wholly analysis [A], this file aside.
- Landing on `main` needs the user's explicit go.

## Progress
- [x] 0 Plan saved on the pushed branch
- [x] 1 Correct facts in place: [A] part, then [M] part
- [x] 2 [M] Scanner reads both layouts
- [x] 3 Named keys: [A] table, then [M] references
- [x] 4 [M] Split `PROTOCOL.md` into `CLOUD.md` and `board/README.md`
- [x] 5 [A] Move and split into `targets/`
- [x] 6 [A] Fix log to `FIXES.md`
- [x] 7 [A] Duplicates and old plans
- [x] Verification
- [ ] Review by the user, then landing on `main`

## Notes for whoever resumes
- `flaky-scan/matomo/` is untracked in the main checkout, so `KNOWLEDGE.md` does not list it.
- fix-12 (#69696) and ux-08 (symfony/ux#4529) merged on 2026-12-18; their §7 rows are left for step 6.
- Pattern check (verification): for each `flaky-scan/<dir>`, run `all`, then list the `- Pattern rows` line of every `out/candidates/*.md` without file names and line numbers. On the base commit: 393 candidates, 254 with at least one row.
- Verification done on 2026-12-18 at `fdd6c8c8`: selftest 85/85, same pattern matches, 57 rows, 66 fix lines, no dead link, commit sides clean, transfer rehearsal identical. Left: the user's review, deleting this file, landing.

---

# flaky-kb hygiene: findings and cleanup plan (v3, after two independent reviews)

## Context
The method docs grew by accretion. `KNOWLEDGE.md` (104 KB) mixes nine target repos, cloud facts and a fix log; `PROTOCOL.md` (71 KB) mixes the core workflow with cloud-only rules and a database publishing manual. Sessions are told to read both. Info about one target is spread over the root, `env/` and five `KNOWLEDGE.md` sections. Several statements are now wrong.

Outcome: one folder per target, a short index, no duplicate rules, and no statement that contradicts the board, GitHub or the code.

**Your decisions:** keep the method/analysis split; group in `targets/<stack>/`; fix log at one line per fix; cloud rules in `CLOUD.md`.

Scan data and `repro/` notes are not reviewed. Edits under `flaky-scan/` and to `repro/TEMPLATE.md` are only those the moves force.

## Should the method split happen now?
**Recommendation: prepare it here, do it later as its own task.**
- The files are nearly separable already: since 2026-12-09, 89 commits touched only method files and 5 mixed both. What blocks easy propagation is the wiring: method files cite `KNOWLEDGE.md` by section number (about 60 lines), so they only fit a repo with the same numbering.
- Step 3 removes that. After it, the other repo needs one table of its own, not the same layout.
- Doing the split now would change content, layout and propagation at once, and needs the other repo's layout, which I can't see.
- Each commit below is **method-only or analysis-only**, marked [M] or [A], so a diff limited to the method's paths is complete and readable.
- **Start the split when** this cleanup has landed and the other repo has taken it once. That first transfer shows what still hurts, and so which mechanism to choose. Nobody here can see that transfer, so the deferred split and its trigger are written in `KNOWLEDGE.md` "This analysis", and the other agent is asked to report back (see Landing).

## Findings

**Wrong or outdated**
| Where | Problem |
|---|---|
| Fix log (`KNOWLEDGE.md` §7) | 37 rows for 75 board records. Ten fixes shown as open are merged (01, 04, 10, 13, 15, 16, 18, 35, 39, 40), as are fix-02, fix-12 and ux-08 (the last two today). fix-36's PR was closed unmerged. Cause: `PROTOCOL.md:50` counts "PR opened" as final, so rows are written early and never revised |
| §6 rows | 142 and 144 give the bare `transient-on-windows` tag, against the 2026-12-17 rule. 160 recommends a fix its own text calls refuted (#69339 merged a tag instead). 162 describes `fread(3)`, but #68677 merged a tag. 177 says "PR not opened". 174 and 179 have broken cells |
| §6b | 201 points to scripts in a lost session scratchpad. 217 says only push events are scanned, but `flaky-scan/pr/` exists |
| "This analysis" | Fixes 12 and 38 given as `dropped`; `psalm` and `matomo` missing. Title says "Symfony", though nine stacks are covered. Two "moved" banners from early December |
| §2 | `ppa.launchpadcontent.net` "still blocked", but it is in `env/allowed-hosts-common.txt`. Rename notes are history |
| Who pushes the fix branch | Since 12-17 the session does. Still "the user" in `flaky_scan.py:3471`, `REVIEW-ARTIFACT.md` (end), `PROTOCOL.md` `push_cmd`, `CANDIDATES-TAB-PLAN.md` |
| Checklists | symfony and ux cite "`KNOWLEDGE.md`, PR stages" (it is in `PROTOCOL.md`); symfony has a pre-rename paragraph; PhpSpreadsheet cites a setup script its env file lacks; livewire advises repeated runs where the protocol wants an injected repro |
| `env/setup-common.sh` | Says the git identity is in `CONTRIBUTING-CHECKLIST.md`; it is in `KNOWLEDGE.md` |
| "Method files are never edited here" | `METHOD-PATHS`, `PROTOCOL.md` (intro, step 8), `PATTERNS.md`, §6 intro. They are edited here directly |
| `discovery/RESULTS.md` | Results table stops at 2026-12-04; the board is the declared source |

**Redundant**
- User rules (identity, unsigned, trailer, compare link) are copied in all 9 checklists and again in `PROTOCOL.md` §1 and `KNOWLEDGE.md`.
- 7 of the 11 per-environment files are stubs repeating the same header.
- §7 notes mostly repeat §6 rows.

**Plan files**
- `MIGRATION-PLAN.md`: closed on 2026-12-03. Delete; git keeps it.
- `CANDIDATES-TAB-PLAN.md`: the page (step 1) is live, with two leftovers: postponed `pipe` counters and symfony/ai record, and the `CD_OLD` cleanup. Step 2 (GitHub Pages) is not started. Keep only the open parts.

## Target layout
```
CLAUDE.md            [A] ~20 lines: what to read for which task
KNOWLEDGE.md         [A] settings, "Where things are" table, old → new map, and what serves
                         several targets: Windows repro (§2b), PHP 8.4 container, PR footer,
                         this analysis's own cloud facts
PROTOCOL.md          [M] ~45 KB: board core, stages, workflow, fixer protocol
CLOUD.md / LOCAL.md  [M] what differs in each kind of session; no target or account names
board/README.md      [M] Candidates tab: layout and publishing
board/PAGES-PLAN.md  [A] the open part of CANDIDATES-TAB-PLAN.md
targets/<stack>/     [A] symfony ux maker-bundle laravel livewire guzzle phpspreadsheet composer debugbar
  README.md          upstream, fork, branch, ids, scan dirs, conventions, test runs, lessons
  CHECKLIST.md       upstream PR rules, plus exceptions to the shared rules
  PATTERNS.md        its §6 rows (44 of 57 are symfony)
  FIXES.md           one line per finished fix
  <env>.sh           its cloud environment, file name unchanged
env/                 [A] setup-common.sh, allowed-hosts-common.txt, Default.sh, flaky-kb.sh
```
A file is created only when it has content. `amp-sqlite3-fork.sh` goes to `targets/symfony/`. `psalm` and `matomo` get a folder when they have more than a scan.

## Steps
Work in a worktree cut from `origin/main` (local `main` was 3 commits behind). Every commit leaves the scanner and the links working.

0. **Make the work survive a stop, before anything else.**
   - Create branch `hygiene-2026-12` from `origin/main`, in the worktree `.claude/worktrees/hygiene-2026-12`.
   - Commit this plan there as `HYGIENE-PLAN.md`, with a progress list (steps 0 to 7, landing) and a "Resume here" section: branch, worktree, base commit, how to continue.
   - Push the branch to `origin` (not `main`), so the plan exists outside this laptop too. The repo is public: no session ids or board URL in it.
   - Save a memory note pointing to the branch and file, so a new session opened days later finds it.
   - **After every commit:** tick the progress list in the same commit and push. Steps 3, 5 and 6 are long, so they are committed target by target or file by file, each one leaving the repo working.
   - **To resume:** open a session in flaky-kb and say "continue the hygiene plan". It reads `HYGIENE-PLAN.md` on the branch, checks `git status` in the worktree for a half-done step, rebases on `origin/main`, and goes on from the first unticked item.
   - `HYGIENE-PLAN.md` is deleted in the last commit before landing. `main` stays untouched until then, so stopping anywhere is harmless.

1. **[A], then [M]: correct facts in place**, so the diff stays readable: the first table, except the fix log.
2. **[M] Scanner reads both layouts.** In `flaky_scan.py`, the candidates step uses `kb_patterns()` on `PATTERNS.md` §1, `KNOWLEDGE.md` §6 if present, then `targets/*/PATTERNS.md` (heading `## 1. `, like the root file). `--kb` keeps its meaning: its folder is the root for `targets/` and `repro/`. Add a selftest case for each layout. This comes before the move: without the §6 heading the scanner silently finds no rows.
3. **[A] then [M] Named keys instead of section numbers.** Add a "Where things are" table to `KNOWLEDGE.md` (conventions, test runs, Windows repro, PR text, patterns, lessons, fix log, checklist, environment file), first pointing at today's sections. Then replace every reference by number in method files, scanner output included, with the key. Forms to cover: "`KNOWLEDGE.md` section N", "sections 3, 6 and 6b" (reviewer agent, reviewer brief), "fix log (section 7)", "KB section 2" (board-refresh skill), and the hardcoded `CONTRIBUTING-CHECKLIST*.md` (`PROTOCOL.md`, reviewer agent). `PROTOCOL.md`'s intro defines the keys.
4. **[M] Split `PROTOCOL.md`.** To `CLOUD.md`: proxy and connector lessons, cloud environments and lazy sync, scheduled tasks, sub-sessions. To `board/README.md`: the Candidates tab parts. Sections 0 and 1 keep their numbers, and each moved heading keeps a one-line pointer, so the board page needs no republishing. Pointer to `CLOUD.md`/`LOCAL.md` at the top. Same commit: `METHOD-PATHS` gets both new files and `flaky-scan/FAILURES-STORAGE.md` (it documents the scanner, and is missing today), says where the method is edited, and its header gets the transfer procedure (see Landing). Also: step 6 before 6a, `push_cmd` retired, only merged, closed, rejected, dropped or already-fixed count as final, and the environment-file lookup becomes the key of step 3 (file still named `<env>.sh`).
5. **[A] Move and split.** `git mv` checklists and env files; split `KNOWLEDGE.md`; point the key table at the new places. Rows move unchanged except for relative links and "row above" wording. Lessons that name no target go to `PATTERNS.md` §2 in a separate [M] commit.
6. **[A] Fix log → `FIXES.md`.** Id, test, branch, PR, outcome, link to pattern row or repro note; finished fixes only, states re-read from the board and GitHub that day. Before cutting a long note, move any finding found nowhere else to its pattern row or the target's README. No session ids or board URL.
7. **[A] Remove duplicates and old plans.** Shared user rules live once; checklists keep their compare URL and exceptions (laravel: no body, no trailer; ux: no AI credit). Stub headers shrink but keep "not versioned yet", which triggers the copy of the script; guzzle's script body is not touched. Drop the results table of `RESULTS.md`, delete `MIGRATION-PLAN.md` (and, in [M], its two mentions in `FAILURES-STORAGE.md`), reduce the tab plan to `PAGES-PLAN.md`, add `CLAUDE.md`.

## Landing and risks
- **Review first.** I show you the branch; I push to `main` only on your go.
- **Live fixers.** fix-34 is in review. At landing I recheck its worktree and carry over any new `KNOWLEDGE.md` edit.
- **Other repo.** The procedure sits in the `METHOD-PATHS` header; after the push I give you the end commit `<to>` to pass on. Its agent:
  1. finds `<from>`, the last state of this repo it took (it may lack older method commits too, so a list of this cleanup's commits would not be enough);
  2. reads the path list from `<to>` (`git show <to>:METHOD-PATHS`), never from its own copy: an old list would drop the rules moved to `CLOUD.md` and `board/README.md`;
  3. applies the diff `<from>..<to>` limited to those paths and, in the same change, adds the key table to its own `KNOWLEDGE.md`, pointing at its existing sections;
  4. reports back what conflicted or was missing: the input for the split.
- **Cloud environments.** Editing `env/setup-common.sh` means each environment shows you one approval card at its next session. Their saved text cites `KNOWLEDGE.md` "This analysis" and `discovery/README.md` 5.1, which both stay.
- **`CLAUDE.md`** was not in your request. It loads by itself in local sessions, not in cloud ones started from the parent folder.

## Verification
- **Nothing lost:** a script lists every non-blank line of the old docs missing from the new tree; each is justified as corrected, duplicate or history.
- Each of the 57 pattern rows is in exactly one `targets/*/PATTERNS.md`; each finished board record has one `FIXES.md` line.
- `flaky_scan.py selftest` passes after every commit (84/84 today, plus the new cases).
- `all` on each scan dir before and after: every candidate matches the same pattern rows.
- No dead relative link; none of the numbered forms of step 3, nor a hardcoded checklist name, left in a method file; no old path outside the map, `repro/` and scan data.
- **Transfer rehearsal:** in a scratch clone at the pre-cleanup commit, run the procedure above; the method files end up identical to `<to>`, and the scanner still finds that clone's §6 rows.
- Each commit is wholly [M] or wholly [A] (the tick in `HYGIENE-PLAN.md` aside), checked against `METHOD-PATHS`; its paths exist, except the "Former names" entry.
- Final read following only the links, as a fixer, a reviewer and a board refresh would.

## Not included
- **The method split itself** (see above).
- The board document `sessions/current`: 23 KB, not updated since 2026-12-04, and every session is told to read it first. Worth a separate cleanup on your go.
- 16 merged, clean worktrees and about 19 merged remote branches: can be removed on your go.
- `flaky-scan/matomo/`, untracked since the 2026-12-12 scan: yours to commit or drop.
- Building the GitHub Pages version.
