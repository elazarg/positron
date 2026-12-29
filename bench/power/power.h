#ifndef POSITRON_BENCH_POWER_H
#define POSITRON_BENCH_POWER_H

#include "../../gate/x86/boot.h"

/* One source is either a literal or a slice of a supplied snapshot.
 * A region address is an identifier. There is no I/O function here. */
enum { POWER_BYTES = 32, POWER_TABLE_MAX = 4096 };
struct source {
    u32 literal;
    u8 offset, width;
};
struct power_map {
    u32 attachment, base, length, extended;
    u32 adapter_status;
    struct source online, bay_status, flags, rate, remaining;
    struct source unit, full;
    u32 status_bytes, info_bytes;
};
struct power_sample {
    u32 attachment, base, valid; /* one bit per readable snapshot byte */
    u64 at_ms;
    u8 bytes[POWER_BYTES];
};
enum freshness { UNAVAILABLE, CURRENT, STALE, WRONG_SOURCE, BAD_TIME };
enum failed_method { READ_PSR = 1, READ_STA = 2, READ_INFO = 4, READ_BST = 8 };
#define UNKNOWN (~0u)
struct power_view {
    enum freshness freshness;
    u32 failed;
    u64 age_ms;
    u32 online, present, flags, unit, rate, remaining, full, percent;
};

/* Bind the entire supported SSDT or invalidate the previous map. Callers
 * supply a fresh nonzero identifier on every change of binding. */
int bind_power(struct power_map *, u32 attachment, const u8 *table, u32 length);
struct power_view read_power(const struct power_map *, const struct power_sample *,
                             u64 now_ms, u32 max_age_ms);

#endif
