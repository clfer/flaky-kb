# The board's Candidates tab and the public Candidates site

Layout of the tab, how its page and rows are published, and the site that shows the same list (section 3). This file belongs to the method (`METHOD-PATHS`). The rest
of the board (records, stages, who writes what): `PROTOCOL.md` section 0.

## 1. What the tab shows
The board page shows the backlog of all stacks as one list, not split by repository: cards (one per cause) and rows (one per test) in groups, most failures first. A "Repository" menu, shared with the Flaky tests tab, narrows both tabs to one repository; the choice is kept in that browser only.

**Data.** `python3 flaky-scan/flaky_scan.py --dir flaky-scan/<dir> candidates` (also run by `all`) writes `flaky-scan/<dir>/out/candidates/{candidates,others,groups}.json` (git-ignored): `candidates.json` the fixer targets, `others.json` every other backlog entry, `groups.json` the cards. `python3 flaky-scan/flaky_scan.py board-files` (no `--dir`) merges every state dir into `flaky-scan/out/board/{candidates,others,groups}.json`; run `all` on each dir first. The tab reads these rows from the board's database, one document per row, which `board-ops` brings up to date (section 2).

Each merged file is `{"meta": [{label, value}], "rows": [...]}`: rows carry `repo`, `dir`, `branch_count` (distinct branches of the failures, shown on rows and cards), `_id` (database document name) and `_h` (content hash), a card's id is `card_id`, `<dir>/<id>`, `meta` gives `commit`, `dirty`, `built`, `branch` (empty in a detached checkout) and `records`. Real bug signatures (`others/realsig`) are not rows: the merged `others.json` only counts them, in `meta` `realsig` (total) and `realsig_by_dir` (JSON text, `[{dir, repo, entries}]`).

The scanner decides the group, not the page (`board_group` in `flaky-scan/flaky_scan.py`, table in `flaky-scan/README.md`, "Candidates tab groups"): each group is a next action, and no fixer target sits in Others. Groups in the order the tab shows them (an empty group is hidden):

- To fix (group `analyzed`, the only one open by default): one card per cause with no board record, most failures first; causes with a single failure sit in a closed "Failed once" fold, since the fixer gate needs a second failure, a known pattern or a sibling fix (`PROTOCOL.md` section 1). On a card, the "Start fixer" prompt comes from `flaky-scan/fixer-prompt.md` (`PROTOCOL.md` section 1, Pick), its ticket from the cause (pre-fix gate, `PROTOCOL.md` section 1). A state-leak cause's card carries a "State leak" label.
- Regressed: Failed again after the fix (status `regressed`), A branch the fix does not reach (status `fixed`, still a candidate).
- To analyze: Flaky signature, Unknown, CI failure with no card (an open CI entry with no cause), Flaky with no cause (a verdict older than `annotate`'s rule that a flaky verdict names its cause).
- CI environment: one card per cause of CI entries (class `infra` or kind `fatal`), fixed outside the tests, with its actionable verdict; no fixer prompt. Cards with no verdict, or failing again after a "no", come first.
- Triaged, open waits: Watch for a repeat (status `triaged`, class `unknown`; it expires after 90 days with no failure before the scan's end).
- On the board: one card per board record (the cause's record, else the entry's own).
- Others: Real bug signature (counts per dir only), Ruled not flaky by triage (`not-flaky`, `wontfix`, closed CI entries included), Watch expired, Already fixed, Unattributed.
- Group not listed (open, shown only when needed): records whose group the page does not know; a warning names the group. Add it to `board/index.html`.

A cause is a slug in the committed `flaky-scan/<dir>/causes.json` (title, mechanism, evidence, fix idea, board record, ticket), created with `flaky_scan.py --dir flaky-scan/<dir> cause`; a flaky entry joins it with `annotate --cause` (`flaky-scan/README.md`, "Causes"). A flaky verdict names its cause in the same call (`annotate --status triaged --override flaky --cause <slug>`): `annotate` refuses it otherwise, unless the entry holds a board record. A card shows the summed failures of its members, which the fixer gate counts (`PROTOCOL.md` section 1), and beside them the number of distinct workflow runs they come from ("at least N" when the rows do not list every failed job): 7 failures in 2 runs are weaker evidence than 7 in 7. The sort uses failures only.

## 2. Candidates tab data
The Candidates tab is page code of the method (`board/index.html`) plus the board's database (a Dashboard, type "Data"), where every row of the three board files is one document. Find the board and name the actions below with the board tools of `PROTOCOL.md` section 0; the board's slug or URL never goes in a repository. Tool names below are the claude-artifacts ones; `ArtifactData` `get`, `list`, `set`/`update`/`batch` and `str_replace` do the same.

Database layout, shared by `flaky_scan.py board-ops` and the page (`flaky-scan/README.md`, "Candidates tab files"):
- Rows: `data/cd/candidates/<_id>`, `data/cd/others-<k>/<_id>` (`k`: the first hex digit of `_id` modulo 4), `data/cd/groups/<_id>`; data = the file row without `_id`. A store dataset reads 1 000 documents at most: no writer leaves more than 900 in one collection. The page reads them through the store datasets `cd-candidates`, `cd-others-0` to `cd-others-3` (merged), `cd-groups` and `cd-build`.
- `data/cd/build/current`: the build on the tab (`commit`, `built`, `branch`, `writer`, `at`, `records` per dataset, `realsig`, `realsig_by_dir`, `shards`) and `state`, `publishing` from a writer's first write to its last, `done` after; the tab warns while it is not `done`.
- `data/cd/sync`: `index-<collection>` (`rows`: `<_id>:<_h>:<version>` per row document, comma-separated), `lock` (`{holder, at, expires}`, 15 minutes; empty `holder` = free) and `files` (the owner's attached files). The lock is the one lock of both writers, taken when free or expired: `board-ops` takes it with `ifVersion` in a first call holding only the lock and the build `publishing`, and opens every later call with an `update` of the lock carrying the version it expects, so a lock taken over stops it at its next call; the page, whose writes carry no `ifVersion`, writes the lock, waits 3 s, reads it back and stops unless it holds it, and reads it again between its write waves.
- Every write to an existing document carries its `ifVersion`; a write that finds another version is refused whole.

**(a) The page, any board editor.** `board/index.html` is the source of the store document `files/index.html`. It follows the type's one-writer rule (text in the HTML, scripts fill only `data-draw` elements): read `artifact-type/reference/one-writer.md` with `describe_type` on the type before changing it. Never change the page in the store only: commit the change to `board/index.html`, then write it.
1. `db_get` `path: "files/index.html"`, note `version`. If it is not the version the last page write recorded in its handover, someone changed the page on the board (its pencil, or a write that skipped this file): fold that change into `board/index.html` and commit it first.
2. Write. A `db_write` or `db_str_replace` argument is capped at 64 KB once JSON-escaped, and `board/index.html` is larger (`wc -c board/index.html`), so it goes in parts that leave the page whole at the end:
   - `split -C 40000 -d board/index.html <tmp>/page-` (cuts at line ends; 40 KB leaves room for the escaping).
   - `db_write` `ops: [{op: "set", path: "files/index.html", ifVersion: <version>, data: {text: <page-00> + "<!--page-continues-->"}}]`.
   - Each next part, in order: `db_str_replace` `path: "files/index.html"`, `field: "text"`, `old_str: "<!--page-continues-->"`, `new_str: <page-NN> + "<!--page-continues-->"`; for the last part `new_str: <page-NN>` alone.
   - A page under 64 KB escaped is one `db_write` `set` with the whole text.

   Between the first and the last call the board shows a cut page: send the calls back to back.
3. `db_get` `files/index.html` again: the text ends with the file's last line and holds no `page-continues`. Record the new `version` and the commit written in your handover.
4. `check`: `db_whoami` gives your id; `db_get` `data/users/<id>/check` until its `at` is later than your write and it says `passed`, or `failed` with a `page` list of what threw and `where`. Read `data/users/<id>/runs` as well: it exists only while something is wrong (a query, a throw, a mark that disagrees with the data). `check` is written by a board page open in your account's browser: one open while you write gives `passed` or `failed`, one opened afterwards writes `check` only on a failure (the Data type's instructions, `describe_type`), so its absence then is no `passed`. Open the board, Candidates tab included, before the write; if `at` does not move, write in the handover that the page is unchecked.

**(b) The rows, any board editor, from a session.** The database takes only builds of the analysis branch (`KNOWLEDGE.md` "This analysis", key **Candidates data branch**, `<ref>` below): the three files' `meta` `commit` is the tip of `<ref>` and `dirty` is `false`. Commits not yet on `<ref>` wait for it.
1. `git -C <kb> fetch`, then a checkout at the tip of `<ref>` with no change under `flaky-scan/`, e.g. `git -C <kb> worktree add --detach <tmp>/cd <ref>` (no `cache/` is needed: the scan inputs are committed). There, `python3 flaky-scan/flaky_scan.py --dir flaky-scan/<dir> all` on each state dir, then `python3 flaky-scan/flaky_scan.py board-files`.
2. `db_list` `collection: "data/cd/sync"`, `limit: 1000`: save the answer as is to a file (`<tmp>/sync.txt`). Same for `collection: "data/cd/build"` (`<tmp>/build.txt`).
3. `python3 flaky-scan/flaky_scan.py board-ops plan --ref <ref> --writer <your session id> --sync <tmp>/sync.txt --build <tmp>/build.txt`. It checks the files, diffs them against the index and writes `flaky-scan/out/board-ops/batch-NN.json`, the lock and the build `publishing` alone in the first, the lock `update` at the head of each next one. It refuses, and nothing is written, when the files do not match `<ref>`, another writer holds the lock (wait until its `expires`, then list again as in step 2), the database is not initialised or a publication was interrupted (the build not `done` under a free or expired lock) (both: (c)), the build's `shards` differs from the script's `CD_SHARDS` (use a `<ref>` whose script matches the page), a collection would hold more than 900 documents, or `flaky-scan/out/board-ops/` still holds the answers of an earlier publication (end it with step 5; `--discard-answers` only for one known to be abandoned). "Nothing to write" ends the publication.
4. Send the batches in order, one `db_write` each, `ops` = the file's array, waiting 2 s after a large one (`plan` prints which); save each answer as is to `answer-NN.json` in the same directory. When a call is refused, send nothing more and go to step 5. A transient error (`unavailable`, `deadline_exceeded`, `internal`, `resource_exhausted`) may hide a call that was written: send the same file once more and save that answer, then go on. When the resend is refused with `version_mismatch`, `db_get` `data/cd/sync/lock`: `holder` your session id means the first send was written (every call holds a write that makes the call itself stale): save `{"landed": true}` and go on; another `holder` took the lock in between (its lock write raises the version just as your first send would): send nothing more, do not run `finish`, and write in your handover that the batch may or may not have been written, so the next publication may be refused and need a re-initialisation as in (c).
5. `python3 flaky-scan/flaky_scan.py board-ops finish`: it reads the answers and writes `final-NN.json` (the index documents, build `done`, the lock released), or says what to do with a refused call (send it once more, plan again, or re-initialise as in (c)).
6. Send the `final-NN.json` batches in order as in step 4, the same resend rule included: a resend refused with `version_mismatch` was written when the lock's `holder` is your session id, or, for the last file (which releases the lock), empty with the `at` that file wrote: go on with the next file; any other lock means it was lost, handled as in step 4. Any other refusal of a final call means the rows are written but not their index: do not run `finish` again; once the lock is free or expired, the database needs a re-initialisation as in (c). Then `check` and `runs` as in (a) step 4; the tab's build line shows the new `built` and `commit`. Remove the worktree of step 1.

Every op passes through the session's output: a publication after a scan is one to three calls, about 60 KB at most each. A whole copy of the rows is the page's job, never a session's: when `plan` gives more than that, a session of the board owner's account attaches the files as in (c) and the owner clicks.

**(c) Initialisation and re-initialisation, from the board's settings view.** The gear on the board, shown to editors only, opens the settings view; it writes only on its buttons. The owner picks the three board files of a build of `<ref>`, checks the commit shown against `<ref>`, uploads them and initialises: the rows, the index, the build, `sync/files`. After a desync (`board-ops` says to re-initialise), the view deletes the row documents and the index and copies the rows again, from the attached files (owner) or from three files picked from your disk (any editor, no upload). A session never (re-)initialises. Any session but the owner's writes "Candidates tab needs a re-initialisation" (or "not initialised") and the commit it would have published in its handover.

**A session of the board owner's account can attach the files, when the user asks for it**, so that the owner only clicks (database already initialised; first done 2026-12-16):
1. Build the three files as in (b) step 1; `meta` `commit` is the tip of `<ref>`, `dirty` is `false`. `db_get` `data/cd/sync/lock` (free or expired) and `data/cd/sync/files` (its `version` and `urls`).
2. `upload_asset` with `candidates.json`, `others.json` and `groups.json` of `flaky-scan/out/board/`; each answer's `sha256` equals the local file's.
3. One `db_write`, `set` `data/cd/sync/files` with that `ifVersion`: `{commit, built, urls: {candidates, others, groups}, at, by, replaced}`, `urls` the three `url` values returned (check each name against its file), `replaced` the former `urls`. Nothing else is written: the rows shown do not change yet.
4. The owner reloads the board, opens the gear, checks the commit of "Attached files" and clicks "Re-initialise from the attached files" ("Publish the changes" reads only files picked from disk). The page deletes the rows and copies them all (a few minutes, the tab is incomplete meanwhile) and must stay open until "Lock released".
5. `db_get` `data/cd/build/current`: `state` `done` and the expected `commit`; `data/cd/sync/lock`: `holder` empty.

**(d) A board of your own.** Anyone can run the tab on their own board: `create_from_type` with the slug of the Dashboard type (`list_types`, "Data") and a title of your own, then one `db_write` with `dash/meta` (`{title}`) and the store datasets the page reads, `datasets/fixes`, `datasets/repos` and `datasets/handovers` (`{title, source: {kind: "store", path: "data/flaky/fixes"}}`, `data/flaky/repos`, `data/flaky/sessions`), then the page as in (a) step 2 (no `ifVersion` on the first write of a document), then the initialisation of (c) from your own three files.

## 3. The public Candidates site
A static GitHub Pages site that shows the same groups, cards and rows as the tab, from the scan results committed in the analysis. Nothing is copied to a database: each push that changes the scans rebuilds it. Its address: `KNOWLEDGE.md` "This analysis", key **Candidates page**.

**Build.** `python3 flaky-scan/flaky_scan.py pages --out <dir>` classifies each scan directory git tracks, without writing its `manual.json`, then writes the page (`board/pages/`) and `data/`:
- `candidates.json`, `others.json`, `groups.json`: the merged rows of section 1, as `{"meta": {...}, "rows": [...]}`, with no database field;
- `realsig.json`: the real bug signatures, one job each, loaded when their section is opened;
- `pipe.json`: what waits for a triage in each directory (`flaky_scan.py pipe`).

It stops, with nothing written, when a scan directory has an uncommitted change, when `pull-requests.json` is malformed, or when a text it would publish holds a claude.ai address, a session or scheduled-task id or a token (`PRIVATE_TEXT`). To see the site locally: `python3 -m http.server -d <dir>`.

**What it shows of a fix.** The pull request once it is open, else the board id; never a board stage, a fix record or a handover. The link comes from the analysis's `flaky-scan/pull-requests.json`, `{"<board id>": "<owner>/<repo>#<number>"}`, which whoever writes `pr_url` on the board also updates. It holds no state. Do not write the reference in the commit message: GitHub would post a mention on the upstream pull request.

**The page.** `board/pages/index.html` holds the text and the templates, `candidates.js` fills them, `style.css` styles them. It names no target and no account. Excerpts, test names and branch names are written by anyone who opens a pull request upstream: they go in `textContent` only, and only `https` addresses become links. The page's Content-Security-Policy allows no inline script or style. A new group of `BOARD_GROUPS` goes in both pages; the selftest checks it. `pages` replaces `__BUILD__` with the commit, so a cached page never reads another build's data unnoticed.

**Deploy.** The analysis holds the workflow, `.github/workflows/pages.yml`; its repository setting Pages > Source is "GitHub Actions". A method change to the page reaches the site with the method merge and its push. Reference copy:
```yaml
name: Candidates site
on:
  push:
    branches: [main]
    paths: ['flaky-scan/**', 'board/pages/**', '.github/workflows/pages.yml']
  workflow_dispatch:
permissions:
  contents: read
concurrency:
  group: pages
  cancel-in-progress: false
jobs:
  build:
    runs-on: ubuntu-24.04
    timeout-minutes: 20
    steps:
      - uses: actions/checkout@v7
        with:
          persist-credentials: false
      - run: python3 flaky-scan/flaky_scan.py selftest
      - run: python3 flaky-scan/flaky_scan.py pages --out _site
      - uses: actions/upload-pages-artifact@v5
        with:
          path: _site
  deploy:
    needs: build
    if: github.ref == 'refs/heads/main'
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    permissions:
      pages: write
      id-token: write
    environment:
      name: github-pages
      url: ${{ steps.deployment.outputs.page_url }}
    steps:
      - id: deployment
        uses: actions/deploy-pages@v5
```
