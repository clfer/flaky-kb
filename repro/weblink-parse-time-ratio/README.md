# fix-46: Symfony\Component\WebLink\Tests\HttpHeaderParserTest::testParseTimeGrowsLinearly

- Board record: `fix-46` · entry ids: `Symfony\Component\WebLink\Tests\HttpHeaderParserTest::testParseTimeGrowsLinearly#2a89d83a` (dirs `symfony` and `pr`), `Symfony\Component\WebLink\Tests\JsonLinksetParserTest::testParseTimeGrowsLinearly#2a89d83a` (dir `pr`) · repository: `symfony/symfony` · base branch: `7.4` (HttpHeaderParserTest); JsonLinksetParserTest exists on 8.2+ only: branch `fix-weblink-jsonlinkset-parse-time-ratio` on `8.2`
- Cause: `weblink-parse-time-ratio`.
- CI failures (11, 2026-12-05..09, all Linux unit jobs, data set `links`, plus one JsonLinksetParserTest `targets`):
  push 7.4 jobs 146503600204 (`60508371 is less than 57577920`), 147443041981 (`34038998 is less than 33996160`),
  push 8.3 job 148147674817 (`30278411 is less than 29883840`); PR jobs 145627712056 and 145627712215 (the PR that
  added the test, #68768, at its first 4x input / 8x bound), 146195724775, 146231910069, 146626251792 (both classes,
  `98122050 is less than 32642560`, `69656288 is less than 51059904`), 147331680882, 147535412265.

## Intent
`testParseTimeGrowsLinearly` (HttpHeaderParserTest: a6a2c6ae7c9, #68768, bound reworked in 5ade7643710;
JsonLinksetParserTest: added in the 8.1 -> 8.2 merge bc4b722dc86) must catch a parser whose time grows quadratically:
one that copies the link provider for each link (`links` / `targets` data sets: `withLink()` per link) or each link
for each relation type and parameter (`parameters` / `attributes`: `withRel()` / `withAttribute()` per item). With 16
times more input, linear parsing takes about 16 times longer and quadratic parsing 256 times; the bound is 64 times.

## Mechanism
The unit job runs every component's suite at once with `parallel -j +3` (`.github/workflows/unit-tests.yml`, "Run
tests": 7 processes on a 4-vCPU runner). The short `links` input parses in ~0.5 ms, well within one scheduler time
slice, so its best of 3 is a run that was not preempted. The 16 times longer input parses in ~10-30 ms, longer than a
slice, so each of its 3 runs also waits while the other processes use the CPU. The wall-clock ratio, ~20 on an idle
machine (16 plus cache effects), then grows with the number of processes sharing the CPU: x3 with 3 processes on one
CPU. It is not noise on the tiny input: the long measurement is stretched systematically, which is why the CI misses
are by 0.1-5% on push runs and up to 36% on PR runs (and 3x once, on the job where both classes failed).
Fingerprint in the job logs: the CI values give ~0.46 ms for the short input and ~30 ms for the long one, while the
same machine class parses the long one in ~10 ms when idle.

The `parameters` / `attributes` data sets take ~1-2 ms for the long input: near a slice, so each run is either
undisturbed or preempted once; best of 3 hides it most of the time (no CI failure), but they fail too under steady
contention.

## Deterministic repro
`contended.sh` (this directory) runs the test N times inside the `sf-php84` container pinned to one CPU, with B busy
PHP loops sharing that CPU:

    cd <fork worktree>
    PATH=<dir holding a composer phar named composer>:$PATH DOCKER_OPTS="-v <this dir>:<this dir> --cpuset-cpus=1" WD=$PWD \
      <kb>/php84.sh sh <this dir>/contended.sh 3 20 src/Symfony/Component/WebLink/Tests/HttpHeaderParserTest.php --filter testParseTimeGrowsLinearly

Before the fix (7.4 at 8bce7ccefa1): idle 5/5 pass; 2 busy loops 5/5 fail, 3 busy loops 40/40 fail, always data set
`links` with the CI message (e.g. `45053627 is less than 36452288`). JsonLinksetParserTest on 8.2: 3 busy loops 9/10
fail (`attributes` 8, `targets` 4).
`samples.php` prints the per-run times of both measurements, idle and under contention.

## Fix and verification
Both measurements now parse the same amount of input: the short input 16 times against the long one once, so that
when parsing is linear both last as long and a shared CPU slows them down alike; the bound becomes 4 times the 16
parses, i.e. still 64 times one parse of the short input. The `parameters` / `attributes` data sets also repeat both
measurements 16 times (new data provider argument `$repeat`), so that they too last longer than a time slice: with
only the 16-parse change they still failed 25-37% of tight-loop trials under 3 busy loops (original: 25%), and 0/100
with the repetition. No assertion removed; the bound per short parse is unchanged (64x); `assertCount()` unchanged.

Results (PHP 8.4.28, sf-php84, laptop with 4 CPUs):
- Fixed tests under contention (`contended.sh`, 30 runs each): HttpHeaderParserTest (7.4, e0949a5509a) and
  JsonLinksetParserTest (8.2, f3b5de3a5ff): 0, 3 and 6 busy loops, 30/30 pass each.
- Intermediate version without the x16 repetition: `parameters` failed 2/140 phpunit runs at 3 busy loops, and
  25-37/100 tight-loop trials, as the original did (25-153 out of 100-200); with it, 0/100.
- Mutation (pre-a6a2c6ae7c9 `HttpHeaderParser.php`: `withLink()` per link, `withRel()`/`withAttribute()` per item):
  the fixed HttpHeaderParserTest fails both data sets 3/3 (`links` ~5x over the bound, `parameters` ~4.2x), ~50 s per
  run. Same mutation written into `JsonLinksetParser.php` (`withLink()` per target, `withAttribute()` per attribute):
  the fixed JsonLinksetParserTest fails both data sets (2 runs captured; `targets` ~5x, `attributes` ~4.5x).
- WebLink suite: 7.4 36 tests OK, 8.2 140 tests OK. The 7.4 commit merges into 8.3 and the 8.2 branch without a
  WebLink conflict.

Pitfall: a mutation swapped into a worktree while a contention loop runs on the same worktree spoils that loop; run
them one after the other.

## Links
- KNOWLEDGE.md section 6 row: `Failed asserting that N is less than M.` in WebLink `testParseTimeGrowsLinearly`
- PR: none. Superseded on 2026-12-16 by upstream 910beb946fa (7.4) and a3f501f0cae (8.2), the same approach plus up to 5 retries; our branches (tips e0949a5509a, f3b5de3a5ff) deleted 2026-12-18.
