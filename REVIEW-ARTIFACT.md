# Review page for a flaky-test fix

A private page that presents the test, its flakiness and the resolution, so the user can review a fix before opening
the PR (user rule, 2026-12-07). This file belongs to the method (`METHOD-PATHS`). The format follows two pages made
by hand in 2026-12; change it when a review shows a section is missing or unused.

## When and where
- **Only when the reviewer answered `GREEN`** (`PROTOCOL.md` section 1, Fixer protocol step 6; the board stage
  becomes `green` in the write that sets `review_url`). Not for `investigating`, `fix-proposed`, `rework`, `on-hold`
  or rejected candidates. A fix that goes back to `rework` and returns to `green` republishes the same page.
- One page per board record, published by the fixer as a **private artifact** (the session's artifact tools,
  `PROTOCOL.md` section 0 **Board tools**: `publish_version`, or the `Artifact` tool). Title:
  `<board id> <TestClass>::<testMethod>`.
- Its URL goes in the board record's `review_url` and, when the analysis has a PR footer (`KNOWLEDGE.md` section 5),
  in the footer of the PR body in `draft_link`; nowhere else: never in a repository, a commit or a handover.
- The page is first for the user's review, then for the readers of the PR that links it: the user shares it publicly
  before opening the PR (a session cannot change the sharing). So write nothing on it that must stay private.
- Everything on the page comes from the fixer's verified material (job logs, the diff, the repro and mutation
  results). A claim that was not checked is shown as not checked.

## Content, in this order
1. **Verdict.** Three sentences at the top: what the test guards (the board record's `intent`), what made it
   unstable, what the fix changes. Then 3-4 key figures: failures / runs in the window, branches or jobs hit, repro
   before → after, mutation check result.
2. **The code, in the order it runs.** Trimmed excerpts with `path:lines` at the failing SHA: the test, the product
   code it exercises, the fixture or data provider that carries the timing or the data. Highlight the lines that
   carry the mechanism; one sentence above each excerpt says why it matters.
3. **What the test checks.** Numbered steps of the test; the steps inside the asserted or measured window are
   highlighted; a "Guards" line states the intent. Several related tests: one column each. A sequence diagram when
   two actors and time are involved (client and server, job and queue, test and clock).
4. **The flakiness.** Every CI occurrence used as evidence: date, branch, job link, the failing value. When the value
   is numeric (a duration, a count, a time of day), a true-scale chart against the bound. When the flake and the real
   bug the test exists for show the same symptom, put them side by side.
5. **Evidence ledger.** One row per claim the diagnosis relies on: the claim, its source, the data, and a tag
   (`holds` / `weak` / `refuted` / `not checked`). Include the mechanism's fingerprint in the failing logs
   (`PATTERNS.md` section 2, "A repro shows sensitivity, not the cause") and the hypotheses that were ruled out.
6. **The resolution.** The diff. A small table of the candidate fixes considered, with a column "still catches the
   real bug?" (where a fix that only silences the failure shows). The mutation check (what was broken in the product
   code, and that the fixed test fails). The injected repro before and after. What is no longer checked, or
   "nothing". **Windows-load fallback** (`PROTOCOL.md` section 1): the real fix of commit 1 as above, its cost (time
   added, extra steps), the decision to move the tests to `transient-on-windows` and who made it, then commit 2's
   diff; the candidate-fixes table lists both, and the page says that dropping commit 2 keeps the real fix.
7. **Sources.** Run and job ids, SHAs, PR numbers, the repro path in the analysis repository. No session ids.

## Form
- **Language toggle EN / FR** (a button, remembered; default from the browser language). Code, identifiers and log
  excerpts stay as they are.
- **Read on a phone first:** one column, code blocks scroll horizontally, diagrams and charts drawn in SVG or HTML
  that fits the width (no ASCII art). Light and dark themes.
- Check the page once at 390 px width (screenshot) before giving the link; fix overlaps.
- Self-contained (no external data); the design guidance of the artifact tool applies.

## Done when
`review_url` is set on the board record with `review_read: "owner"` (the page is private) and `review_title` (the artifact's title), in the same write as the
`green` stage, and the reply to the user gives the page link, with a reminder to share the page publicly before
opening the PR when its footer links it, and with the push command block when the user pushes the
branch (`PROTOCOL.md` section 1, Workflow step 7).
