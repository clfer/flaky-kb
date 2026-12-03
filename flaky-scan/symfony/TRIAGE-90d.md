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

KNOWLEDGE.md section 6 rows added (new patterns on >= 2 entries): DST fall-back hour, `RedisListableIntegrationTest` went away, Lock `LockExpiredException` on store (the AmpSql spawn row was dropped: it is fix log #2).

## Recurrence check (2026-11-30, scan extended to 2026-11-30)
- Upstream fixes cited below: **0 failures after the fix** for 192982a39, c88591f96, 16b341382, 694c35889 (CachingHttpClient), 22b9348a5, 88a6359ad, 35bbda97f, 5185bff49, #68211, #68270, #68183 (ancestry checked with `git merge-base --is-ancestor`, date when the SHA is unknown).
- Exception: `MessagePartTest::testSerialize` failed twice on 7.4 after c8c6b2de6, on 2026-11-01. Cause: the DST fall-back hour (next section), not the old bug.
- **None of the candidates below failed after 2026-11-01** (last failures 09-09..11-01). Their priority depends on whether they fail again; `AsyncDecoratorTraitTest::testPause` stopped after 10-19.
- AmpSql `Starting the process failed` is fix log #2 in KNOWLEDGE.md section 7 (cause (b), #68320 grouped some AmpSql tests `transient-on-windows` on 8.2 on 11-23). `testCreatesTransportForAbsolutePath` is not in that group; last failure 10-22.

### New pattern: DST fall-back hour (gate pass, 7 entries)
`DoctrineTokenProviderTest` (2 tests), `SessionListenerTest` (2), `DelayStampTest::testDelayUntil#4af63f9c`, `PersistentRememberMeHandlerTest::testConsumeRememberMeCookieValidByValidatorWithoutUpdate`, `MessagePartTest::testSerialize`: 2 occurrences each, all in the same two 7.4 Windows runs at 2026-11-01 09:38 UTC. The Windows jobs set `date.timezone=America/Los_Angeles` (`.github/workflows/windows.yml` lines 55 and 172), and 09:38 UTC is inside the repeated 01:00-02:00 PST hour. Evidence: `-0700` expected vs `-0800` (MessagePart), `09:51:02 GMT` vs `08:51:02 GMT` (SessionListener). Fix direction: UTC or fixed-offset dates in these tests; next risky windows are 2027-03-14 and 2027-11-07 (US DST changes).

## Gate pass, new pattern (next fix candidates)
| key | occ. | branches | cause | fix direction |
|---|---|---|---|---|
| `HttpClient\Tests\AsyncDecoratorTraitTest::testPause#6a3b58e7` | 24 | 7.4, 8.2 | `assertTrue($chunk->isTimeout())` in `HttpClientTestCase::testPause` gets a non-timeout chunk on Windows x86; still fails after 694c35889 (7.4, 10-18/19) | let the loop skip non-timeout chunks before the timeout one, or group `transient-on-windows` |
| `HttpClient\Tests\AmpHttpClientTest::testCompletedResponseDoesNotBlockOtherResponses#2a89d83a` | 3 | 7.4, 8.2 | wall-clock `assertLessThan(0.5)` on Windows x86, still after the 10-04 Windows fixes (to 11-01) | `transient-on-windows` group or a wider bound |
| `HttpClient\Tests\HttpClientTraitTest::testNormalizeBodyMultipartForwardStream#854d9dfa` | 6 | 8.2 | `#[Group('network')]` test hits a live URL; the Windows all-extensions job does not pass `--exclude-group network` | add `--exclude-group network` to that job |
| `Messenger\Bridge\AmpSql\...\AmpSqlTransportFactoryTest::testCreatesTransportForAbsolutePath#ed00ea84` (+2 single-occurrence siblings) | 6 | 8.2 | `Could not start the SQLite child process: Starting the process failed` (amphp), Windows x86 minimal-exts 09-06..10-22, i.e. before the #68211 parallelism cap | known: fix log #2 (#68320 grouped sibling tests `transient-on-windows` on 8.2); add this test to that group if it fails again |
| `Messenger\Bridge\Redis\...\RedisListableIntegrationTest::*#77ede551` (6 tests) | 16-22 each | 8.1, 8.2 | all 6 tests of the class fail at `tearDown()` `del` (line 55) with `Redis server went away`, Windows all-extensions only; other Redis suites in the same job pass. Cause unconfirmed | already fixed upstream by #67177 (b38bc908c, 10-19): tearDown ran `del` after a skipped setUp (fix-19) |
| `Messenger\Bridge\Redis\...\RedisExtIntegrationTest::testPendingMessagesAreNotReturnedAsDuplicatesBeforeAck#c7581ec4` | 6 | 8.2 | `Could not acknowledge redis message`, Windows all-extensions 09-02..09-09; cause unconfirmed | investigate; check for recurrence first |
| `FrameworkBundle\Tests\Functional\HttpClientTest::testHttpClientAssertions#246cf1eb` | 19 | 7.4, 8.1, 8.2 | POST with `X-Test-Header` not matched (mocked client) in every unit job of one 09-08 merge-up push, passed on re-run; no recurrence since | rejected (fix-21): branch breakage from the #65889 merge-up, fixed by 0b01b4b83 the same day; the 3 other signatures are branch breakages too |
| `Cache\Tests\Adapter\RedisTagAwareRelayClusterAdapterTest::testPruneRemovesDanglingReferencesFromTagSets#c070a267` | 8 | 8.2 | `isHit()` still true after `invalidateTags()` (last assertion, not `prune()`), Integration (8.4), 09-09..10-14 | already fixed upstream (fix-26): Relay client-side cache served items deleted server-side; #66991 (c0e88671a, 8.2 via 8008fa52c, 10-15); 0 in 375 runs after |
| `TIMEOUT src/Symfony/Component/Cache#56d3c949` | 18 | 7.4, 8.1, 8.2 | the whole Cache suite times out in Windows all-extensions (no test named), to 10-02 | find the hanging test from a full log; check recurrence |
| `Process\Tests\ProcessTest::testCallbacksAreExecutedWithStart#fea8a21c` | 2 | 8.2 | callback never got `foo` before `wait()` returned, Linux unit (8.4); cause unconfirmed | investigate if it recurs |
| `HttpKernel\Tests\EventListener\RateLimitAttributeListenerTest::testRealFixedWindowLimiterHeaderSequenceAcrossCalls#ff17c858` | 2 | 8.2 | `X-RateLimit-Reset` differs by 1 s between two calls of one fixed window (09-08..13); test still uses `assertSame` | compare the reset with a 1 s delta |
| `Lock\Tests\Store\{Pdo,DoctrineDbal}StoreTest::{testSetExpiration,testExpiration,testRefreshLock}` (4 entries) | 2-6 each, 14 total | 7.4, 8.2 | `LockExpiredException: Failed to store` from `checkNotExpired()` after `putOffExpiration()`, mostly Windows all-extensions (one high-deps); needs a stall >= the TTL between `reduceLifetime()` and the check; cause unconfirmed | probe with an injected delay in `putOffExpiration()` before changing the TTLs |
| `Mime\Tests\Crypto\PgpSignerTest::testSignatureVerifiesAgainstTransmittedBytes#81f84ab5` | 2 | 8.2 | gpg detach-sign `Corrupted protection`, Linux unit (8.4); cause unconfirmed | check for a shared `GNUPGHOME` between tests |
| `Messenger\Tests\WorkerTest::testParallelExecutionBatchesMessagesOnTheSameTask#263da791` | 6 | 8.2 | gets `[1, 1]` instead of `[2, 2]`: the parallel children split the batch, Linux unit jobs to 10-12 | check recurrence after the parallel-worker fixes of 11-08..10, then make the batch assignment deterministic |
| `Translation\Tests\Command\TranslationExtractCommandTest::testDumpMessagesAndCleanInRootDirectory#d0f4a6e7` | 2 | 8.2 | `Failed to create` a dir under the temp dir (parent missing), Windows x86; the test dir comes from `tempnam()`, cause unconfirmed | investigate if it recurs |

Already fixed upstream (gate pass, no action): AmpSql `testDelayedDelivery` (16b341382, 10-04); Amp first-request idle timeouts (c88591f96, 10-04: amphp/dns PowerShell warm-up); `CachingHttpClientTest` sleep(61) (694c35889, 10-03); `testHttp2WithPriorKnowledge` did not listen on port (#68183); FrameworkBundle opcache class-table corruption (#68270) and RecursiveDirectoryIterator race (no `Fixtures/var` writer left on 8.2); `ResponseCacheStrategyTest` second boundary (22b9348a5, 10-18); Process trivial-child timeouts (#68211); `SemaphoreStoreTest` system-wide semaphore count (88a6359ad, 10-19); `MessagePartTest::testSerialize` date (c8c6b2de6, 10-19); `CurlCasterTest` live HTTP (35bbda97f, 10-25); `FFICasterTest` buffer over-read (5185bff49, 09-25); `RedisListableIntegrationTest` tearDown after a skipped setUp (#67177, b38bc908c, 10-19; fix-19); Cache whole-suite Windows timeout (#66609, 255a7f7b7, 10-04; fix-22); Process `testIncrementalOutputDoesNotRequireAnotherCall` read loop limit 3 s → 30 s (#66608, dfe6e3072, 8.2 via a8d3bad95, 10-04; fix-23).
