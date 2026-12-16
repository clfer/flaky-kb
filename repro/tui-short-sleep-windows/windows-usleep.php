<?php
// Model of PHP's usleep() on Windows (relative waitable timer): the delay counts from the last system clock tick
// and the wait ends on a tick. PHASE_MS = time since the last tick when the sleep starts; unset = real clock modulo TICK_MS.
namespace FlakyShim {
    function win_usleep(int $us): void
    {
        $tick = (float) (getenv('TICK_MS') ?: 15.625) * 1000;
        $p = getenv('PHASE_MS');
        $phase = false !== $p && '' !== $p ? $p * 1000 : fmod(hrtime(true) / 1000, $tick);
        \usleep((int) max(0, ceil($us / $tick) * $tick - $phase));
    }
}
namespace Symfony\Component\Tui\Tests { function usleep(int $us): void { \FlakyShim\win_usleep($us); } }
namespace Symfony\Component\Tui\Tests\Widget { function usleep(int $us): void { \FlakyShim\win_usleep($us); } }
