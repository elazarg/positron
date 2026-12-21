/* Four user-cued windows, one possible intervention and two fresh checks.
 * Each sample belongs to exactly one window. Nothing fits on check data. */
#include "trial.h"

void forget(struct trial *t) {
    volatile u8 *p = (volatile u8 *)t;
    for (unsigned i = 0; i < sizeof(*t); ++i) p[i] = 0;
    t->axis[0] = t->axis[1] = t->button = -1;
}

void refuse(struct trial *t, enum reason reason) {
    t->stage = STOPPED;
    t->reason = reason;
    t->armed = 0;
}

static int value(struct field f, const u8 *packet) {
    int v = 0;
    for (unsigned i = 0; i < f.width; ++i) {
        unsigned bit = f.bit + i;
        v |= ((packet[bit / 8] >> (bit % 8)) & 1) << i;
    }
    if (f.negative && (v & (1 << (f.width - 1)))) v -= 1 << f.width;
    return v;
}

static int magnitude(int v) {
    return v < 0 ? -v : v;
}

static void add(struct score *s, int delta) {
    s->positive += delta > 0;
    s->negative += delta < 0;
    s->distance += magnitude(delta);
    s->changes += delta != 0;
}

/* A single straight stroke may wander. Ignore a tiny number of large
 * jumps when deciding polarity, but require selectivity across cues. */
static int direction(const struct score *s) {
    if (s->changes < 3) return 0;
    if (s->positive > 2 * s->negative) return 1;
    if (s->negative > 2 * s->positive) return -1;
    return 0;
}

static int overlap(struct field a, struct field b) {
    return a.bit < b.bit + b.width && b.bit < a.bit + a.width;
}

static int identify(struct trial *t, int k) {
    unsigned own = k ? SOUTH : EAST, other = k ? EAST : SOUTH;
    for (unsigned i = 0; i < t->layout.count; ++i) {
        if (t->layout.field[i].width == 1) continue;
        struct score *s = t->records[i].cue;
        int sign = direction(&s[own]);
        if (!sign || s[own].distance <= 3LL * (s[other].distance + s[QUIET].distance)) continue;
        if (t->axis[k] != -1) return 0; /* Two equally plausible channels. */
        t->axis[k] = i;
        t->sign[k] = sign;
    }
    return t->axis[k] != -1;
}

static int switch_bit(struct trial *t) {
    int one = -1;
    for (unsigned i = 0; i < t->layout.count; ++i) {
        struct field f = t->layout.field[i];
        if (f.width != 1 || overlap(f, t->layout.field[t->axis[0]]) ||
            overlap(f, t->layout.field[t->axis[1]]))
            continue;
        struct record *r = t->records + i;
        struct score *s = r->cue, edge = s[t->stage];
        if (s[QUIET].changes || s[EAST].changes || s[SOUTH].changes ||
            edge.positive < (t->stage == PRESS ? 2 : 1) || edge.positive != edge.negative ||
            r->last)
            continue;
        if (one != -1) return -1;
        one = i;
    }
    return one;
}

void advance(struct trial *t) {
    enum stage p = t->stage;
    if (p >= TARGET) return;
    if (p == EAST && !t->samples[EAST]) return refuse(t, SILENT);
    if (p == SOUTH) {
        if (!t->samples[SOUTH]) return refuse(t, SILENT);
        if (t->samples[EAST] < 3 || t->samples[SOUTH] < 3) return refuse(t, SHORT);
        if (!identify(t, 0) || !identify(t, 1) ||
            overlap(t->layout.field[t->axis[0]], t->layout.field[t->axis[1]]))
            return refuse(t, UNCLEAR);
    }
    if (p == PRESS || p == HOLD) {
        t->button = switch_bit(t);
        if (t->button >= 0)
            p = HOLD;
        else if (p == HOLD)
            return refuse(t, WRONG_BUTTON);
        else
            t->extra = 1;
    }
    if (p == WEST || p == NORTH) {
        unsigned k = p == NORTH;
        if (direction(&t->check[k]) != -1 || t->check[k].distance <= 3 * t->check[!k].distance)
            return refuse(t, BAD_DIRECTION);
        t->check[0] = t->check[1] = (struct score){0};
    }
    t->stage = p + 1;
    t->fresh = 1;
}

static int clamp(int n, int max) {
    return n < -max ? -max : n > max ? max : n;
}

static int inside(struct motion c) {
    return c.x >= GOAL_X && c.x < GOAL_X + GOAL_W && c.y >= GOAL_Y && c.y < GOAL_Y + GOAL_H;
}

static void target(struct trial *t, struct motion m) {
    int was = t->cursor.down;
    t->cursor.x = clamp(t->cursor.x + m.x, BOUND_X);
    t->cursor.y = clamp(t->cursor.y + m.y, BOUND_Y);
    t->cursor.down = m.down;
    if (!inside(t->cursor))
        t->armed = 0;
    else if (!was && m.down)
        t->armed = 1;
    else if (was && !m.down && t->armed)
        t->stage = PASSED;
}

/* Single active report. Unknown packet sizes invalidate the entire trial.
 * Callers must validate the layout and remove any leading HID report ID. */
int feed(struct trial *t, const u8 *packet, unsigned n, struct motion *out) {
    enum stage p = t->stage;
    if (p == STOPPED) return 0;
    if (!packet || n != t->layout.bytes) {
        refuse(t, CHANGED);
        return 0;
    }
    if (p < PASSED) {
        if (t->samples[p] >= MAX_SAMPLES) {
            refuse(t, EXCESS);
            return 0;
        }
        ++t->samples[p];
        ++t->total;
    }
    int moves[2] = {0};
    for (unsigned i = 0; i < t->layout.count; ++i) {
        struct field f = t->layout.field[i];
        struct record *r = t->records + i;
        int v = value(f, packet);
        int delta = f.relative ? v : v - r->last;
        if (!f.relative && ((f.width > 1 && t->fresh) || t->total == 1)) delta = 0;
        r->last = v;
        if (p <= HOLD) add(&r->cue[p], delta);
        if (p >= WEST) {
            for (int k = 0; k < 2; ++k) {
                if ((int)i != t->axis[k]) continue;
                moves[k] = delta * t->sign[k];
                if (p < TARGET) add(t->check + k, moves[k]);
            }
        }
    }
    t->fresh = 0;
    if (p < WEST) return 0;
    int down = t->records[t->button].last;
    if (p < TARGET && down) refuse(t, WRONG_BUTTON);
    struct motion m = {clamp(moves[0], 64), clamp(moves[1], 64), down};
    if (p == TARGET) target(t, m);
    if (p != PASSED) return 0;
    *out = m;
    return 1;
}
