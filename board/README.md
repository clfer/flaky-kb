# The board page and the Candidates site

What the public Candidates site shows and how it is built and deployed (sections 1 and 3), and how the private board's page is written (section 2). This file belongs to the method (`METHOD-PATHS`). The rest of the board (records, stages, who writes what): `PROTOCOL.md` section 0.

## 1. What the site shows
The site shows the backlog of all stacks as one list, not split by repository: cards (one per cause) and rows (one per test) in groups, most failures first. A "Repository" menu narrows them to one repository; the choice is kept in that browser only. A link that ends in `#repo=<owner>/<repo>` opens the site on that repository without changing the kept choice (the board's Repos tab uses it). Each repository's name has its own color, given out by the page from the list of repositories: a new one shifts the others. The board links to the site, beside its tabs.

**Data.** `python3 flaky-scan/flaky_scan.py --dir flaky-scan/<dir> candidates` (also run by `all`) writes `flaky-scan/<dir>/out/candidates/{candidates,others,groups}.json` (git-ignored): `candidates.json` the fixer targets, `others.json` every other backlog entry, `groups.json` the cards. The site shows the three files of every state dir merged into one set (`flaky-scan/README.md`, "Candidates files").

The scanner decides the group, not the page (`board_group` in `flaky-scan/flaky_scan.py`, table in `flaky-scan/README.md`, "Candidates groups"): each group is a next action, and no fixer target sits in Others. Groups in the order the site shows them (an empty group is hidden):

- To fix (group `analyzed`, the only one open by default): one card per cause with no board record, most failures first; causes with a single failure sit in a closed "Failed once" fold, since the fixer gate needs a second failure, a known pattern or a sibling fix (`PROTOCOL.md` section 1). On a card, the "Start fixer" prompt comes from `flaky-scan/fixer-prompt.md` (`PROTOCOL.md` section 1, Pick), its ticket from the cause (pre-fix gate, `PROTOCOL.md` section 1). A state-leak cause's card carries a "State leak" label.
- Regressed: Failed again after the fix (status `regressed`), A branch the fix does not reach (status `fixed`, still a candidate).
- To analyze: Flaky signature, Unknown, CI failure with no card (an open CI entry with no cause), Flaky with no cause (a verdict older than `annotate`'s rule that a flaky verdict names its cause).
- CI environment: one card per cause of CI entries (class `infra` or kind `fatal`), fixed outside the tests, with its actionable verdict; no fixer prompt. Cards with no verdict, or failing again after a "no", come first.
- Triaged, open waits: Watch for a repeat (status `triaged`, class `unknown`; it expires after 90 days with no failure before the scan's end).
- With a fix record: one card per board record (the cause's record, else the entry's own), in folds by the state of the fix (section 3): WIP, PR Opened, Already open upstream (someone else's pull request), On hold, PR Merged (merged, entries not marked fixed yet), PR Closed, To release (ended with no pull request, entries still open).
- Others: Real bug signature (loaded when opened), Ruled not flaky by triage (`not-flaky`, `wontfix`, closed CI entries included), Watch expired, Fixed by this analysis (the pull request that fixed the entry is in `pull-requests.json`; with no such number, or a GitLab issue's, its record is merged), Fixed elsewhere, Unattributed.
- Group not listed (open, shown only when needed): records whose group the page does not know; a warning names the group. Add it to `board/pages/index.html`.
- Scans: per state dir, what waits for a triage (`flaky_scan.py pipe`) and the last day scanned.

In To analyze and Others, rows that fail with the same message (numbers apart) are folded together.

A cause is a slug in the committed `flaky-scan/<dir>/causes.json` (title, mechanism, evidence, fix idea, board record, ticket), created with `flaky_scan.py --dir flaky-scan/<dir> cause`; a flaky entry joins it with `annotate --cause` (`flaky-scan/README.md`, "Causes"). A flaky verdict names its cause in the same call (`annotate --status triaged --override flaky --cause <slug>`): `annotate` refuses it otherwise, unless the entry holds a board record. A card shows the summed failures of its members, which the fixer gate counts (`PROTOCOL.md` section 1), and beside them the number of distinct workflow runs they come from ("at least N" when the rows do not list every failed job): 7 failures in 2 runs are weaker evidence than 7 in 7. The sort uses failures only.

## 2. The board page
`board/index.html` is the source of the private board's page, the store document `files/index.html` of a Dashboard (type "Data"). It has three tabs (Flaky tests, Repos, Handovers) and a link to the Candidates site. Find the board and name the actions below with the board tools of `PROTOCOL.md` section 0; the board's slug or URL never goes in a repository. Tool names below are the claude-artifacts ones; `ArtifactData` `get`, `list`, `set`/`update`/`batch` and `str_replace` do the same.

**The link to the site.** The page reads its address from the board, since a method file names no analysis: document `data/flaky/links/candidates`, `{url}`, through the store dataset `links` (`datasets/links`: `{title, source: {kind: "store", path: "data/flaky/links"}}`). Without them the page shows no link.

**The title.** The page's heading: document `data/flaky/links/board`, `{title}`. Without it, "Flaky-test fixes".

**Dates.** Stored in UTC, shown as `dd/mm hh:mm` in the reader's time zone on the three tabs, with the whole UTC date as the tooltip (`ffWhen`). A value that holds a day only shows `dd/mm`.

**The drawing beside the title.** It links to the analysis repository, with `<owner>/<repo>` as its tooltip: document `data/flaky/links/repository`, `{url, color}`, `color` optional (`#rrggbb`, grey without it). Without the document, the drawing has no link. The page holds its own copy of the `<g>` of `board/pages/icon.svg`; the selftest compares them.

**Nested fields.** `dash.data` gives a field that holds an object (a repo document's `pipe`) as JSON text: parse it (`ffRepoPipe`). A local copy of the page fed with the documents as they are does not show the mistake; after a write, read what the open board displays in `data/users/<id>/page`.

**Repositories on a GitLab.** A fix record or a repo document gives its `host` (`gitlab.example.org`): the page links its repository, fork branch and merge request there. Without it, GitHub.

**Writing the page, any board editor.** It follows the type's one-writer rule (text in the HTML, scripts fill only `data-draw` elements): read `artifact-type/reference/one-writer.md` with `describe_type` on the type before changing it. Never change the page in the store only: commit the change to `board/index.html`, then write it.
1. `db_get` `path: "files/index.html"`, note `version`. If it is not the version the last page write recorded in its handover, someone changed the page on the board (its pencil, or a write that skipped this file): fold that change into `board/index.html` and commit it first.
2. Write. A `db_write` or `db_str_replace` argument is capped at 64 KB once JSON-escaped, and `board/index.html` is larger (`wc -c board/index.html`), so it goes in parts that leave the page whole at the end:
   - `split -C 40000 -d board/index.html <tmp>/page-` (cuts at line ends; 40 KB leaves room for the escaping).
   - `db_write` `ops: [{op: "set", path: "files/index.html", ifVersion: <version>, data: {text: <page-00> + "<!--page-continues-->"}}]`.
   - Each next part, in order: `db_str_replace` `path: "files/index.html"`, `field: "text"`, `old_str: "<!--page-continues-->"`, `new_str: <page-NN> + "<!--page-continues-->"`; for the last part `new_str: <page-NN>` alone.
   - A page under 64 KB escaped is one `db_write` `set` with the whole text.
   - Where the client has `db_write_files`, one call does it, whatever the size up to 256 KiB: a JSON file `{"text": <the page>}` in a git-ignored directory of the checkout, `op: "set"`, `ifVersion: <version>`.

   Between the first and the last call the board shows a cut page: send the calls back to back.
3. `db_get` `files/index.html` again: the text ends with the file's last line and holds no `page-continues`. Record the new `version` and the commit written in your handover.
4. `check`: `db_whoami` gives your id; `db_get` `data/users/<id>/check` until its `at` is later than your write and it says `passed`, or `failed` with a `page` list of what threw and `where`. Read `data/users/<id>/runs` as well: it exists only while something is wrong (a query, a throw, a mark that disagrees with the data). `check` is written by a board page open in your account's browser: one open while you write gives `passed` or `failed`, one opened afterwards writes `check` only on a failure (the Data type's instructions, `describe_type`), so its absence then is no `passed`. Open the board before the write; if `at` does not move, write in the handover that the page is unchecked.

## 3. Building and deploying the site
A static GitHub Pages site, built from the scan results committed in the analysis: each push that changes the scans rebuilds it. Its address: `KNOWLEDGE.md` "This analysis", key **Candidates page**.

**Build.** `python3 flaky-scan/flaky_scan.py pages --out <dir>` classifies each scan directory git tracks, without writing its `manual.json`, then writes the page (`board/pages/`) and `data/`:
- `candidates.json`, `others.json`, `groups.json`: the merged rows of section 1, as `{"meta": {...}, "rows": [...]}`;
- `realsig.json`: the real bug signatures, one job each, loaded when their section is opened;
- `pipe.json`: what waits for a triage in each directory (`flaky_scan.py pipe`).

It stops, with nothing written, when a scan directory has an uncommitted change, when `pull-requests.json`, `fix-states.json` or `site.json` is malformed, or when a text it would publish holds a claude.ai address, a session or scheduled-task id or a token (`PRIVATE_TEXT`). To see the site locally: `python3 -m http.server -d <dir>`.

**What it shows of a fix.** The pull request once it is open, else the board id, and the fold its state gives; never the board stage itself, a summary, a note or a handover. The link comes from the analysis's `flaky-scan/pull-requests.json`, `{"<board id>": "<owner>/<repo>#<number>"}` (on GitLab, the merge request's address), which whoever writes `pr_url` on the board also updates. It holds no state, and only our pull requests: someone else's (`other_pr_url` on the board) never goes there. Do not write the reference in the commit message: GitHub would post a mention on the upstream pull request.

**The state of a fix.** `flaky-scan/fix-states.json`, `{"read_on": day, "states": {"<board id>": state}}`, a snapshot of the board that `flaky_scan.py fix-states` writes (`/flaky-kb-board-refresh` runs it); never edit it, and read the status on the board. The page gives its day: between two refreshes the site lags behind the board.

| state | board stages | fold |
|---|---|---|
| `wip` | `investigating`, `fix-proposed`, `in-review`, `rework`, `green` | WIP; PR Opened once `pull-requests.json` has the record |
| `open` | `created`, `ci-failed`, `waiting-for-review`, `commented`, `commented-action`, `requested-change` | PR Opened |
| `already-open` | the same | Already open upstream |
| `hold` | `on-hold`, `maintainer-hold` | On hold |
| `merged` | `merged` | PR Merged |
| `closed` | `rejected` | PR Closed; To release with no pull request |
| `already-fixed`, `dropped` | the same | To release |

A record the file does not hold counts as `wip`. A new stage goes in `STAGE_STATES` (the selftest compares it with the board page's list).

**The page.** `board/pages/index.html` holds the text and the templates, `candidates.js` fills them, `style.css` styles them. It names no target and no account. Excerpts, test names and branch names are written by anyone who opens a pull request upstream: they go in `textContent` only, and only `https` addresses become links. The page's Content-Security-Policy allows no inline script or style. A new group of `BOARD_GROUPS`, or part of one (`SITE_SPLITS`), goes in the page; the selftest checks it. `pages` replaces `__BUILD__` with the commit, so a cached page never reads another build's data unnoticed.

**The tab icon.** `board/pages/icon.svg`, a shaking beaker that holds a snowflake, is the same shape in every analysis; the analysis chooses its colours in `flaky-scan/site.json`, `{"icon": {"light": "#rrggbb", "dark": "#rrggbb"}}` (the line's colour on a light and on a dark tab). Without the file, grey. The site shows it beside its title too, linked to the analysis repository. So do the board (section 2) and the review pages (`REVIEW-ARTIFACT.md`, "Icon").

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
