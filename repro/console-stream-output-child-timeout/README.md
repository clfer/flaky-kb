# fix-52: StreamOutputTest::testDoWriteWritesTheWholeMessageToANonBlockingStream + testDoWriteGivesUpWhenNothingReadsTheStreamAnymore

- Board record: `fix-52` · entry ids: `Symfony\Component\Console\Tests\Output\StreamOutputTest::testDoWriteWritesTheWholeMessageToANonBlockingStream#a87dfd38` (pr/, 6 failures), `Symfony\Component\Console\Tests\Output\StreamOutputTest::testDoWriteGivesUpWhenNothingReadsTheStreamAnymore#0aa27449` (symfony/, 1 failure), cause `console-streamoutput-win-child-deadline` · repository: `symfony/symfony` · base branch: `7.4`
- CI failures, all Windows `x86 / minimal-exts / lowest-php`, 2026-12-10..15:
  - jobs 148958714733, 149392540207, 151702219298, 151733594836, 152346435092, 152599649732: `ProcessTimedOutException: … stream_output_non_blocking.php 1000000" exceeded the timeout of 10 seconds.` (StreamOutputTest.php:85)
  - job 148989877936 (7.4, b87f4340): `The write keeps retrying after the reader went away.` (StreamOutputTest.php:113)

## Intent
Both tests come from symfony/symfony#68738 (f0278bfa53a, 2026-12-04): `StreamOutput` writes a whole message to a non-blocking stream with a slow reader (before, only the first 64 KB were sent), and stops retrying once nothing reads the stream. The 10 s bounds only detect a child that never ends.

## Mechanism
- The bounds start before the child does, so they include the process spawn and the autoload. The job runs up to 12 suites (`SYMFONY_PHPUNIT_MAX_PARALLEL=12`) plus HttpClient on 2 cores; spawns of up to 24 s were seen there in 2026-11 (symfony/symfony#68203).
- Not a retry loop, the triage's other hypothesis. In php-src 8.2.0 `main/streams/plain_wrapper.c`, `PHP_STREAM_OPTION_BLOCKING` returns -1 ("not yet implemented") without `O_NONBLOCK`, which Windows lacks: the child makes one blocking write. `Process` also redirects the output to a temp file on Windows (`WindowsPipes`), so the first test has no pipe there.
- So on Windows these tests do not reach the retry code at all; Linux covers it.
- Confidence: likely. The logs do not show how long the child took to start.

## Deterministic repro
`inject.patch` (in this directory) makes the child start 12 s late.

    git apply <kb>/repro/console-stream-output-child-timeout/inject.patch
    WD=$PWD <kb>/php84.sh ./phpunit src/Symfony/Component/Console/Tests/Output/StreamOutputTest.php --filter testDoWrite

Expected: before the fix, both tests fail with the two CI messages, at lines 85 and 113; after it, 5/5 pass (24 s).

## Fix and verification
Branch `fix-console-stream-output-child-timeout` (8a3f28f202f, test-only, one file): both bounds go from 10 to 60 s, the default timeout of `Process`. No assertion removed or weakened; only a child that ends between 10 and 60 s is now accepted.
- Mutation 1, `doWrite()` without its loop (the bug of #68738): the first test fails, `65536 is identical to 1000005`.
- Mutation 2, `doWrite()` retrying after a failed write: the second test fails after 60 s, `The write keeps retrying after the reader went away.`
- Console suite on 7.4 (sf-php84, Docker, the CI's excluded groups): 1820 tests, 77 skipped, green.
- Independent review: GREEN (2026-12-17). Not run on a Windows runner.

## Windows-load fallback (commit 2)
Decided by the user on 2026-12-17 (`PROTOCOL.md` section 1, "Windows-load fallback"): the real fix adds 50 s to both bounds, judged too heavy for a failure seen only on the Windows x86 job (7/7), under its load (up to 12 suites on 2 cores; the 12 s start repro above).
- Commit 2 (2749e2c714b) reverts 8a3f28f202f and adds `#[Group('transient-on-windows')]` (with its `use` line) to both tests. `git diff 4b7982ac1a0 2749e2c714b`: only those 3 lines.
- Both tests and the class pass on both commits (2/2, 9/9); `--exclude-group transient-on-windows` gives "No tests executed".
- Review of commit 2 (check 8 only, reviewer subagent): GREEN; it re-ran both mutations and the repro on commit 1.
- Dropping commit 2 keeps the 60 s fix; the PR asks the maintainer to say so before merging.

## Links
- KNOWLEDGE.md section 6 row: `exceeded the timeout of 10 seconds.`
