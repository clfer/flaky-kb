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
- Always get the **full exception chain** ("Caused by") from the CI log before guessing. The outer message hides the cause.
- **Check the clock hypothesis before building on it.** An obvious guess such as "file mtimes lag the process clock" can be only marginally true: a probe on two CI runners of the same image showed the lag in 0 and 3 of 20000 tries, by at most 0.2 ms. The main window was between two operations, not between two clocks: the clock was read after the file write (temp file + rename) had set the mtime. Measure the skew on the runner with a probe before blaming it, and simulate the window by shifting the clock function in the code under test.
- **A failed `$this->callback()` matcher prints only the actual object**, not a diff. To find the differing property, reason about which fields are nondeterministic, then reproduce.
- **Check higher branches for an existing fix first:** a flake seen on an old maintained branch may already be fixed on a newer one by a commit that was never merged down. Diff the test between the two branches and run `git log -S'<new code>' upstream/<newer branch> -- <test>` (deepen a shallow clone with `--shallow-since`) before trusting an analyst's "same on every branch".
- **Date the failure against the upmerge, not the PR merge.** In a repository that merges lower branches up, a fix reaches the higher branches hours later through `Merge branch 'X' into 'Y'`: a fix merged at 10:51 reached the failing branch at 13:56, so a failure there at 13:35 predates it. Check with `git merge-base --is-ancestor <fix> <failing-sha>`.
- **Push the commit message right the first time, or use a new branch name.** On a branch with an open PR, force-push only with the user's OK. A first fix branch with a wrong explanation and a `Claude-Session` trailer was superseded by a new branch instead of amended.
- **Deterministic timing repro:** inject the delay at the suspected point instead of looping for a natural failure. A `usleep` to the next second between a file write and the clock read made the old test fail 5/5. A timer that blocks the event loop around a pause expiry failed with the CI message from 0.32 s stalls upward and never at 0.29 s or less, which located the threshold at a 0.3 s idle timeout.
- **Composer infrastructure failures before phpunit runs:** "is a corrupted zip archive (0 bytes)" or a packagist port 443 timeout. Not a test problem: wontfix. flaky_scan.py classifies these as `INFRA …`.
- **A fatal on a `class` line is the engine, not the code.** `Out of memory … on line N` where N is the class declaration means the allocation happened while PHP linked the class (inheritance tables). No application code runs there, so look at the runtime (PHP version, opcache) and at CI-config changes on the branch (`git log upstream/<b> -- .github/workflows/<workflow>.yml`).
- **"allocated N bytes" in an OOM is the process's Zend MM reserve, so it hints at which process died, but check the log.** 20 MB looked like a fresh process-isolated child (~6 MB) rather than a full suite (~190 MB); the real log showed the suite's own PHPUnit process after 23 tests, small because that job filtered each suite down to a handful of tests. Trace probe that is still useful: a temporary `file_put_contents((new \Exception)->getTraceAsString())` at the top of the file. Insulated children read `php.ini`, not the parent's `-d` flags.
- **Search merged CI-config PRs before reproducing an environmental flake.** An environmental flake was already handled upstream by a CI-config PR three days after the failure; the scan session found it, not the fix session.
