# Candidates tab: decisions and plan (2026-12-15)

Decided with the user on 2026-12-15. Counts measured at commit `a0db28b3`.

## What the tab is for
1. Choose the next cause to fix, by number of failures first.
2. See which repositories wait for a scan or a triage.
3. Optional: browse the other categories for missed patterns, or patterns worth pre-filtering.

Constraints: usable from several accounts, few tokens per update, no duplicated data beyond the minimum.

## Decisions
| # | Decision | Why |
|---|---|---|
| 1 | One global list sorted by failures; no grouping by repository on the tab | The user's main criterion |
| 2 | Runs are shown beside failures; the sort stays on failures | One cause has 7 failures in 2 runs, another 10 in 9 |
| 3 | Causes with 1 failure (27 of 68) are folded | The fixer gate needs 2, or 1 and a known pattern or sibling fix |
| 4 | One "All repositories" menu replaces the repository pills, on Flaky tests and Candidates | Pills impractical in use |
| 5 | A "Waiting" view on the Repos tab: to scan, to triage | Need 2 |
| 6 | No more work on the row synchronisation (shards, per-repo collections, row cap) | GitHub Pages removes the copy |
| 7 | Candidates and scan counters move to GitHub Pages, in a dedicated session | An artifact page cannot read GitHub files |
| 8 | Fix records and handovers stay on the artifact for now | Sessions write them live |
| 9 | Need 3 is served by the Pages version | Volume costs no tokens there |

## Step 1: the artifact page (this session)
- [x] `board/index.html`: decisions 1 to 5. No row is republished: the 104 cards already in the database are enough.
- [x] Local test with the rows of the published build (rebuilt at `88878499`: 256 candidates, 1,048 others, 104 cards; fix records were samples), then shown to the user.
- [x] Page written to the board on 2026-12-15 (`files/index.html`, version 134, the `board/index.html` of `01433478`). The sent replacements, replayed on version 95, give that file exactly. The user reloaded the board: everything shows.
- [ ] Postponed by the user on 2026-12-15: `data/flaky/repos` counters (`pipe`) of symfony/symfony and vimeo/psalm, and a new record for symfony/ai.
- [x] `PROTOCOL.md` section 0 and `flaky-scan/README.md` describe the new layout (2026-12-15).

The published page predates `35c5e79b` and `9a77f358`, so the CI environment cards and the "Group not listed" fallback go live with this write too. The rows on the board still carry three older groups (`triaged/ci`, `others/cisig`, `others/premature`): the page shows them under "CI failure with no card" (`CD_OLD`), to remove once no such row is left.

Psalm is not in the list until its triage names causes.

## Step 2: GitHub Pages (dedicated session, before any other work on the rows)
1. Read the board notes that would become public and settle what is removed or reworded (e.g. the Laravel note on pull request descriptions).
2. Choose where the page source lives and add an Actions workflow: on a push to `main` touching `flaky-scan/`, run `classify` and `candidates` on each state directory, then `board-files` and `pipe`, and deploy the result. Generated files are never committed.
   - Measured on a clean clone: 3 min 46 s, 5.8 MB, 0.6 MB gzipped, psalm included. Pages allows 1 GB per site and 10 minutes per deployment.
   - The time on a GitHub runner is not measured.
3. Page: the global list of step 1, the waiting view with computed counters, and the other categories grouped by error message.
4. Enable Pages on the repository (the user, or with their explicit yes).
5. Remove from the artifact: the Candidates tab, its settings dialog and its database rows (deletion: ask first). Remove `board-ops`, the shards, the lock and their documentation and selftests.
6. Decide where the repository decisions (`decision`, written from the page today) are edited: they need a commit, or stay on the artifact.

Open: whether fix records and handovers follow later. It would need a commit and a push per write, while local sessions do not push (`LOCAL.md` section 3).

Sources: GitHub Pages limits, <https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits>.
