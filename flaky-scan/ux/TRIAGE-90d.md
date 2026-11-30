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
| Icons, Css, DesignTokens, Turbo, Upload | 12 | 4 | 6 | 2 |
| **total** | **42** | **21** | **15** | **6** |

Status `fixed` (2026-11-30, merge commit on 3.x, no occurrence after it): 13 entries — navigation-menu screenshots ×4 (#4096), focus/timing ×6 (#4071), Css PHPStan (#4244), Google basic map (#3888), Turbo via Mercure (#4249). Turbo proxy stays `triaged` (watch).
Leaflet info windows: user decision 2026-11-30, wait for a repeat (no fixer).

Real = failure seen on one PR branch only (caused by that PR), or a dependency bump PR (Autocomplete Vitest, dependabot).
Flaky with gate fail (single occurrence, no re-run): Leaflet `page.goto` 30 s timeouts on 3.x (3 entries), Icons `LockIconsCommandTest` (api.iconify.design idle timeout).

## Gate pass, new pattern (next fix candidates)

| key | occurrences | branches | cause | fix direction |
|---|---|---|---|---|
| Toolkit `shadcn/navigation-menu` › opens on hover / still opens after being moved in the DOM (light, dark) | 25 + 25 + 24 + 5 | 3.x + 15 PR branches, 2026-10-13..19 | panel anchored at a fractional x (204.156): text antialiasing alternates between two renderings, ~118 px screenshot diff, since Playwright 1.64 | already fixed upstream: #4096 (70c016c6, 2026-10-19) rounds the panel edge to a whole pixel; 0 occurrences after. No action |
| Toolkit `shadcn/dropdown-menu` › opens a nested radio group in a submenu (dark) | 1 (passed on retry) | fix_comment_parsing, 2026-10-09 | screenshot diff, cause unconfirmed, none since | watch only |
| Autocomplete `FieldAutocompleterTest::testItReturnsBasicResults` | 19 | 3.x + 14 PR branches, any PHP/OS job, 2026-08-31..11-28 | `?query=bar` returns 2 results instead of 1 (`Expected "2" to be equal to "1"`, always `FieldAutocompleterTest.php:43`); the unfiltered request just before returned exactly 2, so no leftover rows; mechanism not found (search is on name/code/id only, no cache) | **fixed upstream by #3881** (3.x, 2026-09-16; ux-05 step 0): `CategoryFactory` default `code` = lowercased Faker name, searched with `LIKE %bar%`; the 3 later failures ran PHP 8.1/8.3 jobs = 2.x-based PRs (2.x still has the old test, security-only branch) |
| Map Google `map.test.ts` › Can render basic map | 9 | 3.x + 5 PR branches, 2026-09-03..25 | the test expected Google's "Oops! Something went wrong." text, which depends on the live Google Maps response (empty after 5 s on firefox) | already fixed upstream: #3888 (3882834c, 2026-09-19) accepts any Google outcome. No action |
| Map Leaflet `map.test.ts` › Can render markers and info windows | 4 | 3.x + 3 PR branches, 2026-09-29..10-22 | after `markers.nth(1).click()` the single popup still shows Paris (`map.test.ts:67`, "Famous for its gastronomy" missing); cause unconfirmed (click during the default popup's autopan?), none since 10-22 | **open candidate, low priority**: wait for the map to settle (`moveend`) before the click, or retry click + assert with `toPass` |
| Css `ReferenceDumperTest::testPhpStanReadsTheReference` | 31 (passed on re-run) | 3.x + 5 PR branches, `php (8.4, lowest)` only, 2026-11-02..11 | `ProcessTimedOutException` (60 s): `--prefer-lowest` installs PHPStan 2.1.39, much slower on this analysis | already fixed upstream: #4244 (b80f89be, 2026-11-11, PHPStan ≥ 2.3); 0 occurrences after. No action |
| Turbo `turbo.test.ts` › Turbo Broadcast — create, update and remove an entity via Mercure | 133 (passed on re-run) | 3.x (80) + 38 PR branches, 2026-09-27..11-15 | the Mercure update is published during `flush()`, before the `<turbo-frame id="api">` response renders; the test fills the old form, the response replaces it, and `id=&remove=remove` is submitted | already fixed upstream: #4249 (c4b69f9c, merged 2026-11-16, waits for `turbo:frame-render`); last 3.x failure 2026-11-15. No action |
| Turbo `turbo.test.ts` › entity stored as a proxy is broadcast on update | 14 | 3.x (2) + 2 PR branches, 2026-10-18..11-26 | same frame-render race (2nd submit before the response renders the song id) | covered by #4249 (race not reproduced there); 3.x clean since 11-03; 11-26 = 6/6 jobs of one PR commit (that PR). Watch |
