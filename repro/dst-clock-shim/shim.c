// Test harness: shifts the wall clock by CLOCKSHIM_TARGET - (real time at process start).
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdlib.h>
#include <time.h>
#include <sys/time.h>
static long delta = 0; static int inited = 0;
static int (*real_cg)(clockid_t, struct timespec *);
static void init(void) {
    if (inited) return; inited = 1;
    real_cg = dlsym(RTLD_NEXT, "clock_gettime");
    const char *t = getenv("CLOCKSHIM_TARGET");
    if (t) { struct timespec ts; real_cg(CLOCK_REALTIME, &ts); delta = atol(t) - ts.tv_sec; }
}
int clock_gettime(clockid_t c, struct timespec *ts) {
    init(); int r = real_cg(c, ts);
    if (c == CLOCK_REALTIME || c == CLOCK_REALTIME_COARSE) ts->tv_sec += delta;
    return r;
}
int gettimeofday(struct timeval *tv, void *tz) {
    struct timespec ts; clock_gettime(CLOCK_REALTIME, &ts);
    if (tv) { tv->tv_sec = ts.tv_sec; tv->tv_usec = ts.tv_nsec / 1000; } return 0;
}
time_t time(time_t *t) { struct timespec ts; clock_gettime(CLOCK_REALTIME, &ts); if (t) *t = ts.tv_sec; return ts.tv_sec; }
