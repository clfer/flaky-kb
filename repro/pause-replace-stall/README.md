# fix-38: HttpClientTestCase::testPauseReplace

- Board record: `fix-38` · entry id: `Symfony\Component\HttpClient\Tests\AsyncDecoratorTraitTest::testPauseReplace#fbd78660` · repository: `symfony/symfony` · base branch: `7.4`
- CI failures, Windows `x86 / minimal-exts / lowest-php` only (the all-extensions Windows job does not run this test),
  `Failed asserting that N is equal to 5 or is less than 5.` (N = 5.1-7.5): 12 push runs (2026-09-20..12-15) and
  25 PR runs (2026-10-12..12-15) as `AsyncDecoratorTraitTest`, 1 PR run as `AmpHttpClientTest` (2026-10-22), plus
  PR job [153839574500](https://github.com/symfony/symfony/actions/runs/49915385412/job/153839574500) (7.4,
  2026-12-16, 5.43 s). `NativeHttpClientTest::testPauseReplace`, the same client, never.
- Reopened 2026-12-17 after the user dropped the first fix (2026-12-02): the stall source was not pinned, the
  Windows/7.4 clustering was not explained, and the only repro was a delay injected on Linux.

## Rates (Windows runs of `windows.yml`, `flaky-scan/pr` and `flaky-scan/symfony` up to 2026-12-15)
| base | PR runs failing | push runs failing |
|---|---|---|
| 7.4 (PHP 8.2.0 in the job) | Oct 1/160, Nov 5/451, Dec 12/542 (2.2%) | Sep-Nov 4/488, Dec 5/258 |
| 8.1 / 8.2 / 8.3 (PHP 8.4.1) | 8.2 Sep-Oct 0/2099; Dec: 8.1 1/124, 8.2 1/154, 8.3 3/801 | 8.2 Dec 2/121, 8.1 Dec 1/98 |

The December rise on 7.4 is not explained.

## Intent
Calling the pause handler a second time replaces the pending pause instead of keeping or extending it: after
`pause_handler(10)` then `pause_handler(0.5)`, the response comes after at least 0.5 s and well before 10 s. Added
with the test in bf2d1cf6e78 ("Improve pause handler", 2020, AmpResponse); `NativeResponse` keeps one `pauseExpiry`
that each call overwrites.

## Mechanism (measured on real Windows runners, nothing injected)
The measured window holds the 0.5 s pause, the client waking up from it, the name lookup of `localhost`, the connect
and the server's reply. `windows.yml` starts the HttpClient suite as a background job and the whole `src\Symfony` run
10 s later, with up to 12 suites in parallel on the 4 vCPUs of `windows-2022`.

Fork runs (branch `ci-repro-fix38`, 7.4 at 4b7982ac1a0, the upstream job copied; the test and the server fixture log
each phase, a sampler logs the load counters every second): run
[50012191851](https://github.com/clfer/symfony-fork/actions/runs/50012191851) with PHP 8.2.0 as upstream 7.4, run
[50012517000](https://github.com/clfer/symfony-fork/actions/runs/50012517000) with PHP 8.4.1 (`ci-repro-fix38-php84`).
Mode `ci` = the upstream step as is (6 jobs each); mode `loop` = the same foreground run while the background loops
`testPauseReplace` of AsyncDecorator, Native and Amp (4 jobs each). 355 samples.
- **Load:** the full suite keeps the CPUs at 100%, processor queue up to 73, for the first ~200-240 s. In `ci` mode
  AsyncDecorator's `testPauseReplace` runs at +117..163 s (inside that phase), Native's at +210..240 s (CPU 0-19%,
  queue 0): this is why one class fails and not the other.
- **Where the seconds go** (windows over 1 s): the client wakes up late from the 0.5 s pause (open 1.4-5.0 s late,
  CPU 100%, queue 16-73: the test process gets no CPU), and the lookup of `localhost` (Native `gethostbynamel()` up to
  9.8 s; Amp up to 16.2 s, its resolver starts `powershell` to read the DNS servers from WMI on its first lookup,
  `amphp/dns` `WindowsDnsConfigLoader`). The server is never the cause: it parses the request as soon as the client is
  connected and answers in ~0 ms. `hrtime()` and `microtime()` agree in every sample: no clock jump.
- **The CI message without injection:** 9 windows over 5 s in `loop` mode. Native family: 3/90 on PHP 8.2.0 (14.45 s =
  4.78 late + 9.17 lookup; 10.30 s = 9.78 lookup; 5.67 s = 5.02 late), 0/124 on PHP 8.4.1. Amp: 2 and 6. In `ci` mode
  (36 samples) the worst were AsyncDecorator 3.11 s and 3.00 s (2.6 and 2.5 s late open).
- PHP 8.2.0 vs 8.4.1 is a hint for the 7.4 clustering, not a proof: the PHP 8.2.0 job with the Native failures was
  also the most loaded one.
- Aside, not this test: two PHP 8.2.0 `loop` jobs hung until the 90-min limit in an `AmpHttpClientTest
  --filter testPauseReplace` process, after the foreground had finished.

## Deterministic repro
Not needed for the mechanism: the failure occurs naturally on the fork's Windows runners with the CI message
(above). The earlier injected repro (fix-38, 2026-12-02): a `usleep()` before `gethostbynamel()` in
`NativeHttpClient::dnsResolve()` fails the test from 4.6 s, 4.4 s passes.

## Fix and verification
Branch `fix-pause-replace-stall` (437346cce8e, rebased on 7.4 at a4c026a3d90), test-only, chosen by the user on
2026-12-17 among the resolutions below: first pause 30 s, assert < 30 s, `hrtime()` (as #67222 for `testPause()`).
- Assertion weakened: the upper bound goes from 5 s to 30 s; no longer checked: a response that arrives between 5
  and 30 s after a replaced pause. The 0.5 s lower bound and the 200 status are kept.
- Mutation: `NativeResponse`'s pause handler made to keep the later expiry (`max()`) instead of replacing it: the
  fixed test fails on Native and AsyncDecorator (30.002 s, `is less than 30`).
- PHP 8.4 container: `testPauseReplace` OK on Native, AsyncDecorator, Amp and Curl (Mock skips it); HttpClient suite
  1629 tests OK (76 skipped, 1 PHPUnit deprecation of AsyncDecoratorTraitTest, not from this test).
- Windows, PHP 8.2.0, same workflow, run side by side (`ci-repro-fix38` rerun
  [50143092260](https://github.com/clfer/symfony-fork/actions/runs/50143092260), `ci-repro-fix38-after`
  [50143098364](https://github.com/clfer/symfony-fork/actions/runs/50143098364)):
  - before: the plain copy of the upstream job failed once with the CI message, AsyncDecorator 6.29 s (5.77 s late
    wake-up, lookup 0.00 s);
  - after: 171 samples, no assertion failure; the plain copy hit the same stall (AsyncDecorator 5.90 s, 5.39 s late
    wake-up) and passed. One unrelated Amp error in a loop job: `amphp/process` could not start the `powershell` of
    Amp's DNS config loader ("Process did not connect to server before timeout elapsed").

## Resolutions weighed (what each still checks)
1. First pause 30 s, assert < 30 s, `hrtime()` (branch `fix-pause-replace-stall`, as #67222 for `testPause()`):
   a pause that is not replaced still gives >= 30 s, the 0.5 s lower bound is kept; tolerates stalls up to 29.5 s
   (max seen 16.8 s under the `loop` load, 7.5 s in CI). A regression makes the test last 30 s.
2. Keep 10 s, assert < 10 s: still tells the two pauses apart, but stalls of 9.6-16.8 s were seen: not enough.
3. `127.0.0.1` instead of `localhost`: removes the lookup stall only; a late wake-up alone reached 5.0 s: not enough
   alone.
4. Assert on the time the client opened the connection: Curl and Amp set `start_time` at `request()`, and the late
   wake-up happens before the open: not enough, and not portable.
5. CI change (HttpClient suite not overlapping the full run, or fewer parallel suites): removes the starvation for
   every HttpClient timing test of the job (fix-12/20/36 siblings cluster there), costs ~4 min per Windows job; a
   maintainer decision.
6. `transient-on-windows`: Linux keeps the check, Windows loses it.

## Links
- KNOWLEDGE.md section 6 row: `Failed asserting that N is equal to 5 or is less than 5.`
