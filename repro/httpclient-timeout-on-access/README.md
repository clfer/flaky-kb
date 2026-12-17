# fix-50: HttpClientTestCase::testTimeoutOnAccess

- Board record: `fix-50` · cause: `httpclient-timeout-on-access-margin` · repository: `symfony/symfony` · base branch: `7.4`
- Entries: `Symfony\Component\HttpClient\Tests\AmpHttpClientTest::testTimeoutOnAccess#06f63396` (`symfony`, `pr`), `…\AsyncDecoratorTraitTest::testTimeoutOnAccess#06f63396` (`pr`)
- CI failures: 10, all in the Windows job `x86 / minimal-exts / lowest-php`, `Failed asserting that exception of type "…\TransportExceptionInterface" is thrown.` Amp: 8 (8.2, 2026-09-08..12-05; pushes 105700107881, 112833395469; last PR job 145680361843). AsyncDecoratorTrait: PR jobs 151067100433 (8.1, 12-13), 152483516185 (8.3, 12-15). None on 7.4, whose test and fixture are identical.

## Intent
When the server sends no headers within the `timeout` option, the first access to the lazy response (`getHeaders()`)
throws a `TransportExceptionInterface` instead of waiting for the answer (d2d63a28e1e, HttpClient contracts, 2019).

## Mechanism
`/timeout-header` answers after 0.3 s, the timeout is 0.1 s. `TransportResponseTrait::stream()` calls `perform()`, which
collects what was received, before it compares the idle time with the timeout; PHP's HTTP wrapper (`NativeHttpClient`,
used by `AsyncDecoratorTraitTest`) also reads waiting data after a late `poll()`. So a test process that does not run
until the answer is there gets the headers, and nothing is thrown. The CI logs show the missing exception only, not the
stall: root cause likely, as for fix-16 (#68514).

## Deterministic repro
The patch freezes the test process (SIGSTOP, then SIGCONT after `$STALL` s) 50 ms after the request. It works for every
client, including Native, whose wait is inside `fopen()` where no PHP code can be injected. PHP must not be PID 1 of the
container (`--init`), or SIGSTOP is ignored.

    git apply <kb>/repro/httpclient-timeout-on-access/freeze-client.patch        # on 7.4
    git apply <kb>/repro/httpclient-timeout-on-access/freeze-client-fixed.patch  # on the fix branch
    DOCKER_OPTS="--init -e STALL=0.5" <kb>/php84.sh php phpunit src/Symfony/Component/HttpClient/Tests/AmpHttpClientTest.php --filter 'testTimeoutOnAccess$'

| freeze | before | after |
|---|---|---|
| 0.1, 0.2 s | 3/3 pass | not run |
| 0.3, 0.5 s | 3/3 fail, CI message | 3/3 pass |
| 1.5 s | not run | 3/3 pass |
| 2.2 s | not run | 3/3 fail (longer than the 2 s answer) |

Same result for Amp (v5), Curl, Native and AsyncDecoratorTrait, 3 runs each. Amp v4 (used by the 7.4 Windows job), 5 runs
each: before, 0.5 and 1.5 s fail; after, they pass. An earlier batch on Amp v4 had 1 of 3 unfixed runs pass at 0.5 s
(not explained). With Amp v4 phpunit exits 1 even when the test passes (deprecation notice): read the result, not the
exit code.

## Fix and verification
- `/timeout-header-slow` (2 s, from #68514) on its own server, port 8067, stopped at the end. Timeout and assertion unchanged.
- **The triage's fix idea (only change the endpoint) breaks the next test:** port 8057 serves one request at a time, so
  `testTimeoutIsNotAFatalError` then fails on Curl and Native (`Idle timeout reached for "…/timeout-body"`).
- Mutation (idle timeout never reached, and the `timeout` of `NativeHttpClient` replaced by 30 s): the fixed test fails on all 4 clients.
- HttpClient suite on 7.4, PHP 8.4: 1607 tests green before and after, same time (without `network`, `tty`, `benchmark`, IPv6, `testUnixSocket`). Amp v4 class: 147 OK.
- Merges into 8.1, 8.2 and 8.3 without an HttpClient conflict. Not run on Windows.
- Independent review: GREEN (2026-12-17), with its own freeze and mutation.
- Time (Linux, PHP 8.4, own bridge network, 3 runs per client, `--log-junit`): `testTimeoutOnAccess` 0.17-0.19 s before
  and after on Amp v5, Curl, Native and AsyncDecoratorTrait; `testTimeoutIsNotAFatalError` 0.80 s before and after; Curl and
  Native classes together 46.4 s before and after (2 runs). The 2 s answer is never waited for: `finally` stops the server.
  Not measured on Windows. Windows-load fallback (PROTOCOL.md section 1): not eligible, condition 3 fails (no measurable cost).
- Left as is: the 0.3 s wait in `testTimeoutIsNotAFatalError` ("wait for the previous test to release the server"), no longer
  needed after this test, harmless; the `/timeout-header` requests with a 0.1 s timeout in `RetryableHttpClientTest` and
  `AsyncDecoratorTraitTest` (same margin, no failure recorded).

## Pitfalls
- Run the suite in its own network namespace (`--network bridge` instead of `host` in `php84.sh`) when other sessions run
  tests on the same machine. One run on the host network lost its server on port 8057 halfway (`Failed to connect to
  localhost port 8057`); two isolated runs were green. A clash is likely, not proven.
- `composer install` refuses `predis/predis` (security advisories): install from a temporary copy of `composer.json`
  without it (`COMPOSER=composer-local.json`), then delete the copy.
