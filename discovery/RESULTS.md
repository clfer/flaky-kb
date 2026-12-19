# Discovery results of this analysis

The analysis side of `discovery/README.md` sections 1 and 6 (procedure there; status of each repo on the board,
`data/flaky/repos`).

## Candidate pool (snapshot 2026-12-03)
- Sources as in `discovery/README.md` section 1, GitHub repos pushed since 2026-09-01: 130 repos.
- Kept: 100 repos with `phpunit/phpunit` or `symfony/phpunit-bridge` in the root `composer.json`.
- The board's repo section lists the top 25 by stars and the top 25 by contributors (39 repos) plus symfony/ux,
  symfony/maker-bundle and api-platform/core.

## Second listing (2026-12-19)
- User request: the major repos that run PHPUnit and were not on the board yet, all kinds (applications and libraries).
- Sources: GitHub's 1,000 most-starred PHP repos pushed since 2026-09-19, the Packagist dependents of
  `discovery/README.md` section 1 (984 packages), and a hand list of large projects that neither source shows well.
- Keep rule, wider than section 1: PHPUnit runs in an active GitHub Actions workflow, even when the root `composer.json` does
  not require it (monorepos, `yoast/phpunit-polyfills`, Codeception). For each repo added, one recent job log was read and shows
  a PHPUnit (or Codeception) test run.
- Left out: no PHPUnit run in GitHub Actions since 2026-09-19, too few runs to show flakes, read-only component mirrors,
  Pest-only projects, and repos a stack already scans.
- Added by hand from what was left, by stars, contributors and CI runs, with no fixed cut-off: 35 repos, 77 on the board.
- GitHub's filtered run counts stop at 2,500: `detail` writes "2500+".

## Results
On the board only (`data/flaky/repos`: `status`, `detail`, `stack`). Watch noted on 2026-12-04, after reading all failed PR logs of PHP-CS-Fixer/PHP-CS-Fixer: `FixCommandTest::testIntersectionPathMode`.
