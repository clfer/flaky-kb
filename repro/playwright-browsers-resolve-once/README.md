# ux-08: symfony/ux browser tests, `(0ms)` + `Error: read ECONNRESET` (Playwright config load in a worker)

- Board record: `ux-08` · cause: `ux-browser-config-no-retries-startup` (6 entries, signature `e8baf3a0`) · repository: `symfony/ux` · base branch: `3.x`
- CI failures: jobs 105210077325 (Dropzone `placeholder.test.ts › Can see homepage`), 108391660201 (Leaflet `Can render basic map`), 111378425405 (Inspector activity-drawer), 128661017158 (Autocomplete dynamic-form and LiveComponent, same job), 99664859199 (Chartjs, log expired). Message: `✘ … (0ms)` then `Error: read ECONNRESET`, no call log, no stack; one of the two workers fails, the other passes.

## Intent
No test is changed. The browser tests check each UX package in chrome-lowest (Chrome 130), chrome-latest (the stable Chrome for Testing) and firefox-latest against `apps/e2e`; the fix must keep chrome-latest = the stable Chrome resolved for the job (`bin/get_browsers.mjs`, 01bea6519 then c5b37fc1c).

## Mechanism
- `playwright.config.base.ts` line 18 awaits `getBrowsers()` (`bin/get_browsers.mjs`) at module load. `resolveBuildId(Browser.CHROME, platform, BrowserTag.STABLE)` GETs `https://googlechromelabs.github.io/chrome-for-testing/last-known-good-versions.json` (`@puppeteer/browsers` 3.3.0, `src/browser-data/chrome.ts` `getLastKnownGoodReleaseForChannel`); the `130.0.6669.0` lookup and the cached `install()` make no request.
- Playwright loads the config in the runner and again in every worker process. A reset connection in a worker throws at config load, which Playwright reports as a `(0ms)` failure of that worker's first test with the bare error.
- The triage's readiness idea is refuted: in all 12 readable logs `symfony serve --daemon` printed "Web server listening" about 2 s before the first test, and the ECONNRESET failures came 2 s to 1 min later, in the middle of the package sequence.
- Fingerprint in the logs: `(0ms)` on the failing test, no `Call log:`, both Chrome and Firefox jobs (the config resolves Chrome even for the firefox project).

## Deterministic repro
`reset-proxy.mjs`: HTTP CONNECT proxy that tunnels the first `PASS` connections and resets the next ones (`resetAndDestroy()` after the 200), so the TLS read fails with `read ECONNRESET`. `zz-probe.test.ts` copied as two files in `src/Dropzone/assets/test/browser/` (two workers, no browser needed). Run in `node:22` (deps: `pnpm install --frozen-lockfile`, then `node ./bin/get_browsers.mjs`):

    docker run --rm --user 1000:1000 -e HOME=/h -e W=$W -v <home>:/h -v <this dir>:/repro -v $W:$W node:22 /repro/run.sh <PASS> <label>

Results (2026-12-12, upstream 3.x 6c4ae3c25):
- Before, `PASS=2` (runner + first worker get through): 3/3 runs fail one worker's test with `(0ms)` + `Error: read ECONNRESET`, the other passes: the CI shape. `PASS=1`: both workers fail the same way. Every connection reset (`run-ci.sh` on the old file): the runner's config load fails, nothing runs.
- After, `PASS=1`: one CONNECT per run (the runner), 2/2 pass. `run-ci.sh` (install step with `GITHUB_ENV`, then every connection reset): 0 CONNECT, 2/2 pass.

## Fix and verification
- Branch `fix-playwright-browsers-resolve-once` (clfer/ux-fork), commit 71f089559 on 3.x 6c4ae3c25, one file `bin/get_browsers.mjs`: `getBrowsers()` returns `JSON.parse(process.env.UX_BROWSERS)` when set, else resolves and sets it (workers inherit the runner's environment); run as a script with `GITHUB_ENV` set, it appends `UX_BROWSERS=…` there, so the workflow's test step makes no request.
- Workers use the shared value: a wrong `executablePath` in `UX_BROWSERS` makes both workers fail to launch (`executable doesn't exist at /nonexistent/chrome`).
- Real browsers (image `node:22` plus Chrome libraries, ffmpeg): probes launch Chrome 130.0.6669.0 and 159.0.8154.59 in both workers with every API connection reset.
- Real suites (`run-suites.sh`, e2e app built as in CI and served by `php -S 0.0.0.0:9876 -t public` in `sf-php84`, own network namespace): Autocomplete 6, Chartjs 4, Dropzone 18, Inspector 15, LiveComponent 18, Translator 8 = 69 tests pass on chrome-lowest and on chrome-latest, 0 API requests.
- Not run: firefox-latest, Map and Turbo packages, `oxfmt`/`oxlint` (their native binaries die with "Illegal instruction" on this laptop).
- No assertion changed.
- Independent review (2026-12-12): GREEN. Breaking the h1 of `apps/e2e/templates/home.html.twig` fails `Can see homepage` on chrome-lowest, chrome-latest and firefox-latest; the repro fails on base 3/3 and passes with the fix 3/3; Dropzone browser suite 54/54 on the three projects (Firefox included).

## Not covered (other causes)
- `ux-browser-firefox-target-closed`: 2 entries, `page.goto: Target page, context or browser has been closed` mid-run, firefox-latest.
- `ux-map-firefox-goto-load-timeout`: 6 Map entries, `page.goto` 30 s load timeout mid-run, firefox-latest only.

## Links
- PR: not opened yet (branch not pushed; the push command and the prefilled PR link are on board record ux-08).
