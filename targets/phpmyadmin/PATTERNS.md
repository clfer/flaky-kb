# Flaky-test patterns: phpmyadmin/phpmyadmin

Seen in this target. Patterns that hold for any target: `PATTERNS.md` at the repository's root (its section 1 gives the
format of a row). `flaky_scan.py candidates` matches the rows of both.

## 1. Classification patterns

| Signature | Cause | Usual fix |
|---|---|---|
| `ElementClickInterceptedException` or `ElementNotInteractableException` right after a query was run on the SQL page (`Database\ProceduresTest::getSqlMode()`, 33 failures in 24 jobs, 2026-09..12) | the results appear while `js/src/sql.js` still collapses the query box above them (`slideToggle('fast')`): everything below moves up by about 580 px in 200 ms, so a click hits another element or is lost | wait until `jQuery("#sqlqueryform :animated").length === 0` before the click, then for the state the click opens; not `waitAjax()` nor a sleep after the click (`repro/procedures-extra-options/`) |
