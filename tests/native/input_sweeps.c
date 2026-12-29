/* The fixture sets the meaning and polarity of an unlabelled packet.
 * The learner only sees layout boundaries, cues and samples. */
#include "trial.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

struct assignment {
    unsigned x, y, button, bit, extra[5], nx, ny;
    int sx, sy;
};
static struct assignment pad;
static struct trial t;
static unsigned tested, live;
static const int stroke[] = {6, 4, 5, 6, 4};
enum variant { DISTANCE, MIRROR, SILENCE, REBOUND, ONE_WAY };

static void start(unsigned x, unsigned y, unsigned button, unsigned signs, unsigned nx,
                  unsigned ny) {
    pad = (struct assignment){.x = x, .y = y, .button = button, .bit = (x + y + button) % 8,
                              .sx = signs & 1 ? -1 : 1, .sy = signs & 2 ? -1 : 1,
                              .nx = nx, .ny = ny};
    unsigned n = 0;
    for (unsigned i = 0; i < 8; ++i)
        if (i != x && i != y && i != button) pad.extra[n++] = i;
    forget(&t);
    t.adaptive = 1;
    assert(boot_fields(&t.layout, 8));
}

static void sample(int x, int y, int down, enum variant variant) {
    u8 report[8] = {0};
    report[pad.x] = pad.sx * x;
    report[pad.y] = pad.sy * y;
    report[pad.button] = down << pad.bit;
    for (unsigned i = 0; i < pad.nx + pad.ny; ++i) {
        int delta = i < pad.nx ? x : y;
        if (variant == SILENCE) delta = 0;
        if (variant == DISTANCE && delta < 0) delta = -delta;
        report[pad.extra[i]] = i & 1 ? delta : -delta;
    }
    struct motion m;
    assert(!feed(&t, report, 8, &m));
}

static void fit(void) {
    sample(0, 0, 0, DISTANCE);
    advance(&t);
    for (int i = 0; i < 5; ++i) sample(stroke[i], 0, 0, DISTANCE);
    advance(&t);
    for (int i = 0; i < 5; ++i) sample(0, stroke[i], 0, DISTANCE);
    advance(&t);
}

static void sweep(unsigned expected, enum variant v) {
    assert(t.stage == SOUTH && t.probe == expected && cue(&t) == expected);
    for (int i = 0; i < 10; ++i) {
        int d = stroke[i % 5] * (i >= 5 && v != ONE_WAY ? -1 : 1);
        sample(expected == SWEEP_X ? d : 0, expected == SWEEP_Y ? d : 0, 0, v);
    }
    if (v == REBOUND) sample(1, 1, 0, v);
    advance(&t);
}

static void check_binding(void) {
    assert(t.stage == PRESS && !t.probe);
    assert(t.axis[0] == (int)pad.x && t.axis[1] == (int)pad.y);
    assert(t.sign[0] == pad.sx && t.sign[1] == pad.sy);
    for (int i = 0; i < 4; ++i) sample(0, 0, !(i % 2), DISTANCE);
    advance(&t);
    assert(t.stage == WEST && t.layout.field[t.button].bit == 8 * pad.button + pad.bit);
    for (int i = 0; i < 5; ++i) sample(-stroke[i], 0, 0, DISTANCE);
    advance(&t);
    assert(t.stage == NORTH);
    for (int i = 0; i < 5; ++i) sample(0, -stroke[i], 0, DISTANCE);
    advance(&t);
    assert(t.stage == TARGET);
    for (int i = 0; i < 4; ++i) sample(42, 7, 0, DISTANCE);
    sample(0, 0, 1, DISTANCE);
    sample(0, 0, 0, DISTANCE);
    assert(t.stage == PASSED);
    ++tested;

    /* Compare the selected three fields with a full scan on data the
     * calibration never received. Include saturation and unrelated bits. */
    struct trial scan = t;
    scan.adaptive = 0;
    for (int i = 0; i < 64; ++i) {
        struct motion a, b;
        u8 bytes[8];
        for (int j = 0; j < 8; ++j) bytes[j] = 17 * i + 47 * j + tested;
        assert(feed(&t, bytes, 8, &a) && feed(&scan, bytes, 8, &b));
        assert(a.x == b.x && a.y == b.y && a.down == b.down);
        assert(a.down == ((bytes[pad.button] >> pad.bit) & 1));
        ++live;
    }
    struct motion a;
    u8 short_packet[7] = {0};
    assert(!feed(&t, short_packet, 7, &a) && t.reason == CHANGED);
    forget(&t);
    assert(!t.probe && !t.choices[0] && !t.choices[1] && !t.total && t.button == -1);
}

static void permutations(void) {
    for (unsigned x = 0; x < 8; ++x)
        for (unsigned y = 0; y < 8; ++y)
            for (unsigned b = 0; b < 8; ++b) {
                if (x == y || x == b || y == b) continue;
                for (unsigned signs = 0; signs < 4; ++signs)
                    for (unsigned nx = 0; nx <= 2; ++nx)
                        for (unsigned ny = 0; ny <= 2; ++ny) {
                            start(x, y, b, signs, nx, ny);
                            fit();
                            assert(t.choices[0] == 1 + nx && t.choices[1] == 1 + ny);
                            if (nx && nx >= ny) sweep(SWEEP_X, DISTANCE);
                            if (ny) sweep(SWEEP_Y, DISTANCE);
                            if (nx && ny > nx) sweep(SWEEP_X, DISTANCE);
                            check_binding();
                        }
            }
}

static void refusals(void) {
    for (unsigned k = 0; k < 2; ++k) {
        for (enum variant v = MIRROR; v <= ONE_WAY; ++v) {
            start(1, 4, 7, 2, !k, k);
            fit();
            sweep(SWEEP_X + k, v);
            assert(t.stage == STOPPED && t.reason == TIED && !t.probe && t.button == -1);
        }
        start(0, 1, 2, 0, !k, k);
        fit();
        advance(&t);
        assert(t.stage == STOPPED && t.reason == TIED);
        start(0, 1, 2, 0, !k, k);
        fit();
        for (int i = 0; i <= MAX_SAMPLES; ++i) sample(0, 0, 0, DISTANCE);
        assert(t.reason == EXCESS && t.sweeps[k] == MAX_SAMPLES);
    }
    start(1, 2, 0, 1, 2, 1);
    fit();
    sweep(SWEEP_X, DISTANCE);
    refuse(&t, CHANGED);
    advance(&t);
    assert(t.stage == STOPPED && !t.probe && t.reason == CHANGED);
    start(3, 4, 1, 0, 1, 0);
    fit();
    t.total = (TARGET + 1) * MAX_SAMPLES;
    sample(0, 0, 0, DISTANCE);
    assert(t.reason == EXCESS);
}

int main(void) {
    permutations();
    refusals();
    assert(tested == 8 * 7 * 6 * 4 * 9 && live == tested * 64);
    printf("assignments %u, live comparisons %u, trial bytes %zu\n", tested, live, sizeof(t));
}
