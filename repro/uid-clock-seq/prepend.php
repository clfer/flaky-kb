<?php

// fix-37 repro: in Symfony\Component\Uid, make chosen time-based uuid_create() calls return a
// clock_seq of 'a984', a value that symfony/polyfill-uuid (CI has no ext-uuid) draws 1 time in
// 16384 (random_int(0, 0x3FFF) | 0x8000), equal to the clock_seq of the node used by
// UuidFactoryTest::testCreateTimed.
// A984_CALLS = comma-separated 1-based indexes of the time-based calls to rig (default: all).
// Run: php -d auto_prepend_file=<this file> .phpunit/phpunit-*/phpunit <test> --filter 'testCreateTimed$'

namespace Symfony\Component\Uid;

function uuid_create(int $type = 0): string
{
    static $n = 0;
    $uuid = \uuid_create($type);

    if (\UUID_TYPE_TIME !== $type) {
        return $uuid;
    }

    $calls = getenv('A984_CALLS');
    if (false === $calls || \in_array((string) ++$n, explode(',', $calls), true)) {
        $uuid = substr_replace($uuid, 'a984', 19, 4);
    }

    return $uuid;
}
