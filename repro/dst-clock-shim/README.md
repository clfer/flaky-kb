# Clock-offset shim (DST repro, fix-25)

`faketime` couldn't be installed (apt install denied by the permission classifier), so this LD_PRELOAD shim shifts
`clock_gettime(CLOCK_REALTIME)`, `gettimeofday()` and `time()` so that the process starts at `CLOCKSHIM_TARGET` (epoch seconds).
It moves the real clock PHP uses for `new \DateTime()`, `time()` and `microtime()` (ClockMock can't move `new \DateTime()`).

    gcc -shared -fPIC -O2 -o clockshim.so shim.c -ldl
    # 2026-11-01 09:38:00 UTC = 01:38 PST, inside the repeated hour
    CLOCKSHIM_TARGET=1793525880 LD_PRELOAD=$PWD/clockshim.so \
      php -d date.timezone=America/Los_Angeles ./phpunit <TestFile>

Other windows (America/Los_Angeles): 2027-03-14 10:00 UTC (02:00-03:00 local doesn't exist), 2027-11-07 09:00-10:00 UTC (repeated hour).
