# pma-01: ProceduresTest::testAddProcedure, testEditProcedure, testDropProcedure

- Board record: `pma-01` · entry id: `UNATTRIBUTED Selenium (Database/Procedures)#40b9188f` · repository: `phpmyadmin/phpmyadmin` · base branch: `QA_5_2`
- CI failures: 33 in 24 jobs, 2026-09-29 to 12-15, e.g. jobs 122413786021 and 122443787239. 13 are `ElementClickInterceptedException` at `ProceduresTest.php:70`, 20 `ElementNotInteractableException` at `:73`. Both lines are in `getSqlMode()`.

## Intent
A stored procedure can be created, edited, executed and dropped through the Routines page. `getSqlMode()` is only a fixture: it reads the full `@@GLOBAL.SQL_MODE`, which `setUp()` relaxes and `tearDown()` restores and checks.

## Mechanism
On success of a query, `js/src/sql.js` inserts the results, then in the same task triggers `#togglequerybox`, whose handler runs `slideToggle('fast')` on the query box above. "Extra options" goes from y=920 to y=338 in 200 ms (3-4 px/ms, for a button 31 px high). `dbQuery()` waits for `.result_query` only, with a 500 ms poll: when the poll lands in the slide, the button leaves the click point before the click is dispatched. Another element gets the click (`:70`), or nothing opens and "Full texts" is still hidden 2 s later (`:73`). A server that answers in about 400 ms puts the poll there; a faster one leaves the slide finished.

Fingerprint in the CI logs: the element that receives the click changes from job to job (`html`, `.sqlqueryresults`, `#selflink`, the print button, a table cell), as expected from a moving page.

`master` still has the slide. Its helper (51b5c19, fcf654a, 2023) only waits after the click: adapted to `QA_5_2`, it fails 3/3 under the repro below.

## Deterministic repro
The real slide, at its real speed, repeated 11 times so that the click always meets it:

    sed "s/\$link.siblings().slideToggle('fast');/for (var i = 0; i < 11; i++) { \$link.siblings().slideToggle('fast'); }/" js/dist/sql.js > /tmp/sql-rep11.js
    WEB_OPTS="-v /tmp/sql-rep11.js:$PWD/js/dist/sql.js:ro" <kb>/targets/phpmyadmin/selenium.sh up
    <kb>/targets/phpmyadmin/selenium.sh test pma test/selenium/Database/ProceduresTest.php

Before the fix: 2 of 3 tests fail at `:70` with the CI message; called in a loop, `getSqlMode()` fails 18/21. After it: 3/3 pass, loop 9/9. With no page change and `SLOW_MS=400`: 1/4 calls failed before, 12/12 pass after. With the slide stretched to 1.5 s, the unfixed helper gave both messages, `:70` and `:73`.

## Fix and verification
Wait for the end of the animation before the click, then for `#extraOptions.collapse.show` instead of `sleep(2)`. No assertion removed or weakened. Mutation (create, edit and drop report success without running their query): 3/3 fixed tests fail on their own checks. Class 3/3 on the unmodified page.
