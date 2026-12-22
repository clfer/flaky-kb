# phpmyadmin/phpmyadmin

Ids and scan directory: `KNOWLEDGE.md` "This analysis". Upstream PR rules: `CHECKLIST.md`.

## Test runs
- **Selenium tests:** `<kb>/targets/phpmyadmin/selenium.sh` from the worktree: `install`, `up`, `test pma test/selenium/Database/ProceduresTest.php`, `down` (usage in its header). `test/selenium` on `QA_5_2`, `tests/end-to-end` on `master` (the script is written for `QA_5_2`). About 35 s per test; two stacks can run side by side.
- Static checks of a changed file, in the `pma-php84` image: `vendor/bin/phpcs <file>` and `vendor/bin/phpstan analyse <file>`. On one file alone PHPStan always reports the two PHPUnit attribute classes as missing.

## Lessons
- The Selenium jobs print testdox, which the scanner does not read: take the exception and the `...Test.php` line numbers from each job log. The line, not the test name, gives the cause: failures of three tests were all in one `setUp()` helper (pma-01).
- `waitAjax()` reads `AJAX.active`, which only the page loader sets: it does not wait for the `$.post` of a query, nor for an animation.
