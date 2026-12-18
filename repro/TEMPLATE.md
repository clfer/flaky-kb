# <board id>: <TestClass>::<testMethod>

<!-- Copy to repro/<slug>/README.md (slug = the fix branch name without "fix-"). Long investigation notes go here,
     not in the pattern table, KNOWLEDGE.md key Patterns (one short row that links here) or in `annotate --notes` (one line).
     The candidate brief links this file when it names the test method, or the board id in its first line.
     Keep the first line as it is above. No session ids, no board URL. -->

- Board record: `<id>` · entry id: `<key>#<sig>` · repository: `<owner>/<repo>` · base branch: `<base>`
- CI failures: <run/job links, the exact failure message>

## Intent
<1-2 sentences: what the test must catch, and where that was read (test body, the commit/PR that added it, the
product code, a fixture or data provider). If the intent looks wrong or obsolete: stop and ask the user first
(PROTOCOL.md section 1, "Test intent").>

## Mechanism
<file:line, the timing window or shared state, why the CI runner hits it; the fingerprint of this mechanism found in
the failing job logs (or "not found": then the mechanism is not confirmed)>

## Deterministic repro
<the injection (patch in this directory), the commands, and the expected result before and after the fix>

    git apply <kb>/repro/<slug>/<inject>.patch
    <test command (KNOWLEDGE.md key Test runs, through the test runner of "This analysis")> <TestFile> --filter <method>

Expected: before the fix, N/N fail with `<CI message>`; after it, N/N pass.

## Fix and verification
<what changed and why the intent is kept: the mutation check (which product behaviour was broken, and that the fixed
test still fails); every assertion removed or weakened and what is no longer checked; the suite results; the reviewer
verdict>

## Links
- Pattern row (KNOWLEDGE.md key Patterns): `<signature>`
- PR: <upstream PR, once opened>
