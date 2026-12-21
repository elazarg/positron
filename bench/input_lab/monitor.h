/* Private protocol on the lab application's own handle. The observer sees
 * the transcript at the input boundary. The estimator has no observer API. */
#ifndef POSITRON_MONITOR_H
#define POSITRON_MONITOR_H
#include "driver.h"

enum { CHUNK = 80, FRAME = 106, NO_CUE = 10, LINKS = 6 };
struct stream {
    u32 id, size, idle;
    u8 cue, done;
    /* At most 8 windows of 8192 reports with length tags, plus metadata. */
    u8 data[8 * 8192 * 65 + 4096];
};
struct observer {
    void (*inventory)(u8 counts[LINKS]);
    void (*display)(const struct stream *, unsigned, u8[37][37]);
    const char *(*connect)(int);
    int (*exchange)(const struct stream *);
};
static const struct guid observer_id = {
    0x7a70802a, 0x2a4c, 0x4e55, {0x92, 0xc4, 0x19, 0x7b, 0x51, 0x1d, 0x73, 0x8f}};
void optical(const u8 *, u8[37][37]);
#endif
