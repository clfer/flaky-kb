# fix #NN: <TestClass>::<testMethod>

<!-- Copy to repro/<slug>/README.md (slug = the fix branch name without "fix-"). Long investigation notes go here,
     not in KNOWLEDGE.md section 6 (one short row that links here) or in `annotate --notes` (one line).
     The candidate brief links this file when it names the test method, or the board number in its first line. -->

- Board record: `fix-NN` · entry id: `<key>#<sig>` · base branch: `X.Y`
- CI failures: <run/job links, the exact failure message>

## Mechanism
<file:line, the timing window or shared state, why the CI runner hits it>

## Deterministic repro
<the injection (patch in this directory), the commands, and the expected result before and after the fix>

    git apply ../flaky-kb/repro/<slug>/<inject>.patch
    ./phpunit <TestFile> --filter <method>

Expected: before the fix, N/N fail with `<CI message>`; after it, N/N pass.

## Fix and verification
<what changed and why it is safe; the component suite result; the reviewer verdict>

## Links
- KNOWLEDGE.md section 6 row: `<signature>`
- PR: <upstream PR, once opened>
