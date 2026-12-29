#include "power.h"

static int missing(struct source src, const struct power_sample *s) {
    u32 mask = ((1u << src.width) - 1) << src.offset;
    return (s->valid & mask) != mask;
}

/* The caller checks every dependency of the method before decoding. */
static u32 number(struct source src, const struct power_sample *s) {
    if (!src.width) return src.literal;
    u32 value = 0;
    for (u32 i = 0; i < src.width; ++i) {
        u32 pos = src.offset + i;
        value |= (u32)s->bytes[pos] << (8 * i);
    }
    return value;
}

static int active(u32 sta) {
    /* ACPI 6.5 §6.3.7. Present, enabled, functioning, no reserved bits. */
    return sta < 32 && (sta & 11) == 11;
}

struct power_view read_power(const struct power_map *m, const struct power_sample *s,
                             u64 now_ms, u32 max_age_ms) {
    struct power_view v = {UNAVAILABLE, 0, 0, UNKNOWN, UNKNOWN, UNKNOWN, UNKNOWN,
                           UNKNOWN, UNKNOWN, UNKNOWN, UNKNOWN};
    if (!m->attachment || !s) return v;
    if (s->attachment != m->attachment || s->base != m->base) {
        v.freshness = WRONG_SOURCE;
        return v;
    }
    if (s->at_ms > now_ms) {
        v.freshness = BAD_TIME;
        return v;
    }
    v.age_ms = now_ms - s->at_ms;
    if (v.age_ms > max_age_ms) {
        v.freshness = STALE;
        return v;
    }
    v.freshness = CURRENT;

    /* _PSR reports an online source. It says nothing about charging. */
    if (active(m->adapter_status)) {
        if (missing(m->online, s)) v.failed |= READ_PSR;
        else {
            u32 ac = number(m->online, s);
            if (ac <= 1) v.online = ac;
        }
    }
    if (missing(m->bay_status, s)) {
        v.failed |= READ_STA;
        return v;
    }
    u32 bay = number(m->bay_status, s);
    if (!active(bay)) return v;
    v.present = !!(bay & 16);
    if (!v.present) return v;
    /* A failed read is different from a complete read returning an
     * unknown quantity. Withhold an entire partially read package. */
    if ((s->valid & m->info_bytes) != m->info_bytes) v.failed |= READ_INFO;
    else {
        u32 unit = number(m->unit, s), full = number(m->full, s);
        if (unit < 2) {
            v.unit = unit;
            if (full && full <= 0x7fffffff) v.full = full;
        }
    }
    if ((s->valid & m->status_bytes) != m->status_bytes) {
        v.failed |= READ_BST;
        return v;
    }
    u32 state = number(m->flags, s);
    if (state > 15 || (state & 3) == 3) return v;
    v.flags = state;
    if (v.unit == UNKNOWN) return v;
    u32 rate = number(m->rate, s), remaining = number(m->remaining, s);
    if (rate <= 0x7fffffff) v.rate = rate;
    if (remaining <= 0x7fffffff) v.remaining = remaining;
    /* A larger remaining value can indicate a stale full-capacity report.
     * Keep both observations and refuse a percentage instead of clamping. */
    if (v.full != UNKNOWN && v.remaining <= v.full)
        v.percent = (u32)(100ULL * v.remaining / v.full);
    return v;
}
