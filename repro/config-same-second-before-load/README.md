# fix #40: ResourceCheckerConfigCacheTest::testIsFreshWhenResourceIsWrittenInSameSecondBeforeBeingLoaded

`inject-second-boundary.patch` (on 8.2) makes `ResourceCheckerConfigCache::write()` sleep (fully qualified `\usleep`, so ClockMock does not see it) to the next real second right after `dumpFile()` has written the meta file, when `REPRO_SECOND_BOUNDARY` is set.

    git apply ../flaky-kb-clfer/repro/config-same-second-before-load/inject-second-boundary.patch
    WD=$PWD php84.sh env -u HTTP_PROXY -u http_proxy REPRO_SECOND_BOUNDARY=1 php phpunit \
      src/Symfony/Component/Config/Tests/ResourceCheckerConfigCacheTest.php --filter testIsFreshWhenResourceIsWrittenInSameSecondBeforeBeingLoaded

Expected: unchanged test fails with `Failed asserting that false is true.` (5/5); with `#[Group('time-sensitive')]` it passes (5/5).
