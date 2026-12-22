# phpmyadmin PR checklist (for flaky-test fixes)

Last verified: 2026-12-22 (pma-01 fixer). **Re-verify before each PR.**

| Rule | Source |
|---|---|
| Target `QA_5_2` when the test fails there (fixes to a released version go to its QA branch; it is merged up into `master`). | `.github/PULL_REQUEST_TEMPLATE.md`; merges `Merge branch 'QA_5_2'` in `master` |
| **Every commit needs a `Signed-off-by` line** (DCO), with the commit identity: `git commit --signoff`. **Standing approval (user, 2026-12-22):** sessions add the user's line to fix commits for this project without asking. It covers phpmyadmin only; without this approval the line is the user's to give. | `CONTRIBUTING.md` "Patches submission"; `DCO`; PR template |
| PR body: "Description", then the template's checklist; `Fixes #` only with an issue. | `.github/PULL_REQUEST_TEMPLATE.md` |
| Descriptive commit messages; no commit that only repairs a previous one. | PR template |
| `Co-Authored-By` of an AI tool is accepted in practice; no rule on AI found in `CONTRIBUTING.md` or the template. | commits b86500c673, 4f61100589 on `QA_5_2` |
| Test-only change: no `ChangeLog` entry (none in the Selenium fixes read). | #20172, #19417, #19132 (titles only) |
| Code of `QA_5_2` runs on PHP 7.2.5 and later. | `composer.json` |
