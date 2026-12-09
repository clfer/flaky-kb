# Flaky-test patterns that hold for any target

This file belongs to the method (`METHOD-PATHS`). An analysis keeps the patterns of its own targets in `KNOWLEDGE.md`
sections 6 and 6b. `flaky_scan.py candidates` matches the rows of both tables against the failure excerpts, and each
candidate brief links the rows that matched. A row or lesson that names no target goes here, written in a checkout of
the method and received by the analysis through its merge of the method (`PROTOCOL.md` section 1 step 8); the
examples may come from any analysis whose data is public.

## 1. Classification patterns
One row per pattern, 3 cells: a backticked failure signature in cell 0 (`flaky_scan.py` matches it against excerpts),
the cause in a sentence or two, the usual fix.

| Signature | Cause | Usual fix |
|---|---|---|
| Same test + same error failing in one job on ≥ 3 consecutive runs of a branch, no green run in between (e.g. 9 HttpClient `testGetRequest`/`testHeadRequest` with `two strings are identical` in `unit (8.6)` on 7.4/8.1/8.2, 2026-09-21) | branch / environment breakage (here a PHP 8.6 change), fixed within a day | REAL (`series` rule, flaky_scan.py); counting failed tests per job was rejected: a slow runner makes several flaky tests fail together (job 108241536939, 8 KO, 2026-09-25) |
| `Remaining direct deprecation notices (N)` in high-deps | a new dependency release | REAL, not flaky |
| `cannot extend final class` in lowest-php | a dependency release | REAL |
| Live external service in a test: Map Google `Can render basic map` expected Google's "Oops! Something went wrong." text (9 occurrences, fixed by #3888, 3882834c); Icons `LockIconsCommandTest` idle timeout on `api.iconify.design` (1 occurrence, 3.x dev job) | the result depends on a third-party response time or content | make the assertion accept every outcome of the service (#3888), or mock it (`MockHttpClient`) |

## 2. Investigation lessons
- Always get the **full exception chain** ("Caused by") from the CI log before guessing. The outer Symfony message hides the cause.
- **Check the clock hypothesis before building on it.** For fix #3 the obvious guess ("NTFS mtimes lag PHP `time()`") was only marginally true. A probe on windows-2022 (`.github/clock-probe.php` on `ci-repro-config`) showed 0/20000 on one runner, and 3/20000 with ≤ 0.2 ms lag on another. The main window is between two operations, not between two clocks: `time()` is read after `dumpFile()` (temp file + rename) has set the mtime. Fix #3 Windows repro: before 0/400, after 0/400 (runs 44952497179, 44953962727). `repro/config-cache-clock-skew.php` simulates it by shifting `time()` in the class namespace.
- **A failed `$this->callback()` matcher prints only the actual object**, not a diff. To find the differing property, reason about which fields are nondeterministic, then reproduce.
- **Check higher branches for an existing fix first (fix #14):** a flake seen on 5.4 may already be fixed on 6.4+ by a commit that was never merged down. Diff the test on 5.4 vs 6.4 and run `git log -S'<new code>' upstream/6.4 -- <test>` (deepen a shallow clone with `--shallow-since`) before trusting an analyst's "same on 6.4/7.4".
- **Date the failure against the upmerge, not the PR merge.** An upstream fix reaches 7.4/8.x hours later through `Merge branch 'X' into 'Y'`. Fix #4: #68198 merged on 6.4/7.4 at 10:51, reached 8.2 at 13:56 (4107c1eb622); the 8.2 failure was on ee61eda818 (13:35), so it predates the fix. Check with `git merge-base --is-ancestor <fix> <failing-sha>`.
- **Push the commit message right the first time, or use a new branch name.** On a branch with an open PR, force-push only with the user's OK. Fix #3's first branch (`fix-config-cache-corrective-build-clock`) had a wrong explanation and a `Claude-Session` trailer, so it was superseded by a new branch instead of amended.
- **Deterministic timing repro (reviews of fix #3 and #4):** inject the delay at the suspected point instead of looping for a natural failure. Fix #3: `usleep` to the next second between `dumpFile()` and `time()` in `write()`, which makes the old test fail 5/5. Fix #4: a Revolt timer that blocks the loop around the pause expiry. It fails with the CI message from 0.32 s stalls upward and never at 0.29 s or less, so the threshold is the 0.3 s idle timeout.
- **Composer infrastructure failures before phpunit runs:** "is a corrupted zip archive (0 bytes)" or a packagist port 443 timeout. Not a test problem: wontfix. flaky_scan.py classifies these as `INFRA …`.
- **A fatal on a `class` line is the engine, not the code.** `Out of memory … on line N` where N is the class declaration means the allocation happened while PHP linked the class (inheritance tables). No Symfony code runs there, so look at the runtime (PHP version, opcache) and at CI-config changes on the branch (`git log upstream/<b> -- .github/workflows/windows.yml`). Fix #6.
- **"allocated N bytes" in an OOM is the process's Zend MM reserve, so it hints at which process died, but check the log.** Fix #6: 20 MB looked like a fresh child (an insulated `KernelBrowser` child is ~6 MB, a full FrameworkBundle suite ~190 MB). The real log showed the FrameworkBundle PHPUnit process itself after 23 tests: the all-extensions job passes `--requires-php-extension …`, so each component runs only a handful of tests and stays small. Trace probe that is still useful: a temporary `file_put_contents((new \Exception)->getTraceAsString())` at the top of the file. Insulated children read `php.ini`, not the parent's `-d` flags.
- **Search merged CI-config PRs before reproducing an environmental flake.** Fix #6 was already handled upstream by #68270 three days after the failure; the scan session found it, not the fix session.
