# symfony/ux — triage of the `flaky` + `new` backlog entries (scan window 2026-08-30..11-28)

Scope: 42 entries of `ux/backlog.json` whose effective class was flaky and status `new` (2026-11-30).
Evidence: up to 3 most recent job logs per entry (`cache/extract/`), test code on 3.x/2.x, `git log` of the maintained branches.
Gate pass = ≥ 2 occurrences, or passed on re-run / Playwright retry.

## Batches

| component | entries | flaky | real | unknown |
|---|---|---|---|---|
| Toolkit (browser + PHP) | 14 | 11 | 2 | 1 |
| Autocomplete (PHP + Vitest) | 8 | 1 | 7 | 0 |
| Map (Google, Leaflet browser) | 8 | 5 | 0 | 3 |

## Gate pass, new pattern (next fix candidates)

| key | occurrences | branches | cause | fix direction |
|---|---|---|---|---|
| Toolkit `shadcn/navigation-menu` › opens on hover / still opens after being moved in the DOM (light, dark) | 25 + 25 + 24 + 5 | 3.x + 15 PR branches, 2026-10-13..19 | panel anchored at a fractional x (204.156): text antialiasing alternates between two renderings, ~118 px screenshot diff, since Playwright 1.64 | already fixed upstream: #4096 (70c016c6, 2026-10-19) rounds the panel edge to a whole pixel; 0 occurrences after. No action |
| Toolkit `shadcn/dropdown-menu` › opens a nested radio group in a submenu (dark) | 1 (passed on retry) | fix_comment_parsing, 2026-10-09 | screenshot diff, cause unconfirmed, none since | watch only |
| Autocomplete `FieldAutocompleterTest::testItReturnsBasicResults` | 19 | 3.x + 14 PR branches, any PHP/OS job, 2026-08-31..11-28 | `?query=bar` returns 2 results instead of 1 (`Expected "2" to be equal to "1"`, always `FieldAutocompleterTest.php:43`); the unfiltered request just before returned exactly 2, so no leftover rows; mechanism not found (search is on name/code/id only, no cache) | **open candidate**: reproduce with `--repeat` and dump the response + SQL on failure |
| Map Google `map.test.ts` › Can render basic map | 9 | 3.x + 5 PR branches, 2026-09-03..25 | the test expected Google's "Oops! Something went wrong." text, which depends on the live Google Maps response (empty after 5 s on firefox) | already fixed upstream: #3888 (3882834c, 2026-09-19) accepts any Google outcome. No action |
| Map Leaflet `map.test.ts` › Can render markers and info windows | 4 | 3.x + 3 PR branches, 2026-09-29..10-22 | after `markers.nth(1).click()` the single popup still shows Paris (`map.test.ts:67`, "Famous for its gastronomy" missing); cause unconfirmed (click during the default popup's autopan?), none since 10-22 | **open candidate, low priority**: wait for the map to settle (`moveend`) before the click, or retry click + assert with `toPass` |
