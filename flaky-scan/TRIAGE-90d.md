# Triage of the 90-day flaky backlog (symfony/symfony)

Scope: `backlog.json` entries whose effective class is `flaky` with status `new` (113 entries, 2026-11-30).
Logs: at most the 3 most recent jobs per entry (`cache/extract/`, not committed).
Gate pass = >= 2 occurrences, or passed on re-run (same commit). Notes: `annotate --notes '<pattern or cause>; gate: pass|fail'`.

## Batches
| batch | component | entries | flaky | real | unknown |
|---|---|---|---|---|---|
| 1-3 | HttpClient | 38 | 34 | 4 | 0 |
| 4 | Messenger (AmpSql, Redis) | 15 | 15 | 0 | 0 |
| 6 | FrameworkBundle, SecurityBundle | 15 | 12 | 0 | 3 |

## Gate pass, new pattern (next fix candidates)
| key | occ. | branches | cause | fix direction |
|---|---|---|---|---|
| `HttpClient\Tests\AsyncDecoratorTraitTest::testPause#6a3b58e7` | 24 | 7.4, 8.2 | `assertTrue($chunk->isTimeout())` in `HttpClientTestCase::testPause` gets a non-timeout chunk on Windows x86; still fails after 694c35889 (7.4, 10-18/19) | let the loop skip non-timeout chunks before the timeout one, or group `transient-on-windows` |
| `HttpClient\Tests\AmpHttpClientTest::testCompletedResponseDoesNotBlockOtherResponses#2a89d83a` | 3 | 7.4, 8.2 | wall-clock `assertLessThan(0.5)` on Windows x86, still after the 10-04 Windows fixes (to 11-01) | `transient-on-windows` group or a wider bound |
| `HttpClient\Tests\HttpClientTraitTest::testNormalizeBodyMultipartForwardStream#854d9dfa` | 6 | 8.2 | `#[Group('network')]` test hits a live URL; the Windows all-extensions job does not pass `--exclude-group network` | add `--exclude-group network` to that job |
| `Messenger\Bridge\AmpSql\...\AmpSqlTransportFactoryTest::testCreatesTransportForAbsolutePath#ed00ea84` (+2 single-occurrence siblings) | 6 | 8.2 | `Could not start the SQLite child process: Starting the process failed` (amphp), Windows x86 minimal-exts 09-06..10-22, i.e. before the #68211 parallelism cap | check for recurrence after b78cc10dc; else retry the spawn in `Connection::setup()` |
| `Messenger\Bridge\Redis\...\RedisListableIntegrationTest::*#77ede551` (6 tests) | 16-22 each | 8.1, 8.2 | all 6 tests of the class fail at `tearDown()` `del` (line 55) with `Redis server went away`, Windows all-extensions only; other Redis suites in the same job pass. Cause unconfirmed | investigate (memurai dropping the connection?) |
| `Messenger\Bridge\Redis\...\RedisExtIntegrationTest::testPendingMessagesAreNotReturnedAsDuplicatesBeforeAck#c7581ec4` | 6 | 8.2 | `Could not acknowledge redis message`, Windows all-extensions 09-02..09-09; cause unconfirmed | investigate; check for recurrence first |
| `FrameworkBundle\Tests\Functional\HttpClientTest::testHttpClientAssertions#246cf1eb` | 19 | 7.4, 8.1, 8.2 | POST with `X-Test-Header` not matched (mocked client) in every unit job of one 09-08 merge-up push, passed on re-run; no recurrence since | low priority: investigate only if it recurs |

Already fixed upstream (gate pass, no action): AmpSql `testDelayedDelivery` (16b341382, 10-04); Amp first-request idle timeouts (c88591f96, 10-04: amphp/dns PowerShell warm-up); `CachingHttpClientTest` sleep(61) (694c35889, 10-03); `testHttp2WithPriorKnowledge` did not listen on port (#68183); FrameworkBundle opcache class-table corruption (#68270) and RecursiveDirectoryIterator race (no `Fixtures/var` writer left on 8.2).
