# Discovery results of this analysis

The analysis side of `discovery/README.md` sections 1 and 6 (procedure there; status of each repo on the board,
`data/flaky/repos`).

## Candidate pool (snapshot 2026-12-03)
- Sources as in `discovery/README.md` section 1, GitHub repos pushed since 2026-09-01: 130 repos.
- Kept: 100 repos with `phpunit/phpunit` or `symfony/phpunit-bridge` in the root `composer.json`.
- The board's repo section lists the top 25 by stars and the top 25 by contributors (39 repos) plus symfony/ux,
  symfony/maker-bundle and api-platform/core.

## Results (2026-12-03)
| repo | status | handoff |
|---|---|---|
| doctrine/dbal, doctrine/orm, api-platform/core | no | none |
| laravel/framework | scan | `laravel-coordinator` |
| cakephp/cakephp | partial (user: run a full scan) | `cakephp-coordinator` |
| composer/composer | partial (single fix) | `composer-fixer-cmp-01` |
| PHP-CS-Fixer/PHP-CS-Fixer | no (2026-12-04, after reading all failed ci PR logs; watch FixCommandTest::testIntersectionPathMode) | none |
