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
| 7 | Process, Cache, HttpKernel | 15 | 15 | 0 | 0 |
| 8 | Lock, Mime, Validator, Doctrine bridge | 15 | 13 | 0 | 2 |
| 5+9 | Messenger core; Ldap, VarDumper, DI, Routing, BrowserKit, AssetMapper, Console, OptionsResolver, PropertyInfo, Translation | 15 | 14 | 0 | 1 |
| late | Validator (`ValidationBundleTest::testMappingPaths`, entered the scope after a re-classification) | 1 | 0 | 0 | 1 |
| **total** | | **114** | **103** | **4** | **7** |

KNOWLEDGE.md section 6 rows added (new patterns on >= 2 entries): AmpSql SQLite child spawn, `RedisListableIntegrationTest` went away, Lock `LockExpiredException` on store.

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
| `Process\Tests\ProcessTest::testIncrementalOutputDoesNotRequireAnotherCall#9388e36c` | 16 | 8.2 | the read loop never collects `012` within 30 s on Windows x86 (09-06..10-03); cause unconfirmed | check recurrence on 8.2 after 10-03, then probe the Windows pipe read |
| `Cache\Tests\Adapter\RedisTagAwareRelayClusterAdapterTest::testPruneRemovesDanglingReferencesFromTagSets#c070a267` | 8 | 8.2 | `isHit()` still true after `prune()`, Integration (8.4), 09-09..10-14; cause unconfirmed | investigate (cluster replication lag?) |
| `TIMEOUT src/Symfony/Component/Cache#56d3c949` | 18 | 7.4, 8.1, 8.2 | the whole Cache suite times out in Windows all-extensions (no test named), to 10-02 | find the hanging test from a full log; check recurrence |
| `Process\Tests\ProcessTest::testCallbacksAreExecutedWithStart#fea8a21c` | 2 | 8.2 | callback never got `foo` before `wait()` returned, Linux unit (8.4); cause unconfirmed | investigate if it recurs |
| `HttpKernel\Tests\EventListener\RateLimitAttributeListenerTest::testRealFixedWindowLimiterHeaderSequenceAcrossCalls#ff17c858` | 2 | 8.2 | `X-RateLimit-Reset` differs by 1 s between two calls of one fixed window (09-08..13); test still uses `assertSame` | compare the reset with a 1 s delta |
| `Lock\Tests\Store\{Pdo,DoctrineDbal}StoreTest::{testSetExpiration,testExpiration,testRefreshLock}` (4 entries) | 2-6 each, 14 total | 7.4, 8.2 | `LockExpiredException: Failed to store` from `checkNotExpired()` after `putOffExpiration()`, mostly Windows all-extensions (one high-deps); needs a stall >= the TTL between `reduceLifetime()` and the check; cause unconfirmed | probe with an injected delay in `putOffExpiration()` before changing the TTLs |
| `Mime\Tests\Crypto\PgpSignerTest::testSignatureVerifiesAgainstTransmittedBytes#81f84ab5` | 2 | 8.2 | gpg detach-sign `Corrupted protection`, Linux unit (8.4); cause unconfirmed | check for a shared `GNUPGHOME` between tests |
| `Messenger\Tests\WorkerTest::testParallelExecutionBatchesMessagesOnTheSameTask#263da791` | 6 | 8.2 | gets `[1, 1]` instead of `[2, 2]`: the parallel children split the batch, Linux unit jobs to 10-12 | check recurrence after the parallel-worker fixes of 11-08..10, then make the batch assignment deterministic |
| `Translation\Tests\Command\TranslationExtractCommandTest::testDumpMessagesAndCleanInRootDirectory#d0f4a6e7` | 2 | 8.2 | `Failed to create` a dir under the temp dir (parent missing), Windows x86; the test dir comes from `tempnam()`, cause unconfirmed | investigate if it recurs |

Already fixed upstream (gate pass, no action): AmpSql `testDelayedDelivery` (16b341382, 10-04); Amp first-request idle timeouts (c88591f96, 10-04: amphp/dns PowerShell warm-up); `CachingHttpClientTest` sleep(61) (694c35889, 10-03); `testHttp2WithPriorKnowledge` did not listen on port (#68183); FrameworkBundle opcache class-table corruption (#68270) and RecursiveDirectoryIterator race (no `Fixtures/var` writer left on 8.2); `ResponseCacheStrategyTest` second boundary (22b9348a5, 10-18); Process trivial-child timeouts (#68211); `SemaphoreStoreTest` system-wide semaphore count (88a6359ad, 10-19); `MessagePartTest::testSerialize` date (c8c6b2de6, 10-19); `CurlCasterTest` live HTTP (35bbda97f, 10-25); `FFICasterTest` buffer over-read (5185bff49, 09-25).
