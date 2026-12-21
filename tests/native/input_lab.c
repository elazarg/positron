/* An independent packet producer. It chooses offsets and directions,
 * then withholds the mapping from the study. No machine data. */
#include <assert.h>
#include <string.h>
#include "trial.h"

static struct trial t;
static struct motion observed;
static u8 packet[MAX_PACKET];

static void send(void) {
    int live = t.stage == PASSED;
    assert(feed(&t, packet, t.layout.bytes, &observed) == live);
}

static void put(unsigned bit, unsigned width, int value) {
    for (unsigned i = 0; i < width; ++i, ++bit) {
        unsigned mask = 1u << (bit % 8);
        if ((unsigned)value & (1u << i))
            packet[bit / 8] |= mask;
        else
            packet[bit / 8] &= ~mask;
    }
}

struct device {
    unsigned x, y, flag;
    int h, v, a, b;
};

static void move(struct device *d, int dx, int dy, int button) {
    d->a += d->h * dx;
    d->b += d->v * dy;
    put(d->x, 12, d->a);
    put(d->y, 12, d->b);
    put(d->flag, 1, button);
    send();
}

static void contact(unsigned gap, unsigned order, int h, int v) {
    /* Lie in the field usages, but give the correct scalar boundaries. */
    u8 descriptor[] = {0x05, 13,   0x09, 5,    0xa1, 1,    0x85, 9,    0x75, gap,  0x95, 1,
                       0x81, 3,    0xa4, 0x05, 1,    0x09, 0x31, 0x09, 0x31, 0x75, 12,   0x95,
                       2,    0x81, 2,    0xb4, 0x09, 0x42, 0x75, 1,    0x81, 2,    0xc0};
    struct device d = {gap + 12 * order, gap + 12 * (1 - order), gap + 24, h, v, 2048, 2048};
    forget(&t);
    memset(packet, 0, sizeof(packet));
    assert(touch_fields(&t.layout, descriptor, sizeof(descriptor)));
    assert(t.layout.id == 9 && t.layout.count == 3 && t.layout.bytes == (gap + 32) / 8);
    move(&d, 0, 0, 0);
    advance(&t);
    for (int i = 0; i < 10; ++i) move(&d, 9, (i % 2) ? 1 : -1, 0);
    advance(&t);
    for (int i = 0; i < 10; ++i) move(&d, 0, 7, 0);
    advance(&t);
    assert(t.stage == PRESS);
    for (int i = 0; i < 4; ++i) move(&d, 0, 0, !(i % 2));
    advance(&t);
    assert(t.stage == WEST && !t.extra);
    assert(t.axis[0] == (int)order && t.axis[1] == (int)(1 - order));
    assert(t.sign[0] == h && t.sign[1] == v && t.button == 2);
    for (int i = 0; i < 5; ++i) move(&d, -9, 0, 0);
    advance(&t);
    for (int i = 0; i < 5; ++i) move(&d, 0, -7, 0);
    advance(&t);
    assert(t.stage == TARGET);
    move(&d, 0, 0, 1);
    for (int i = 0; i < 3; ++i) move(&d, 50, 8, 1);
    move(&d, 0, 0, 0);
    assert(t.stage == TARGET); /* drag from outside */
    move(&d, 0, 0, 1);
    move(&d, 0, -40, 1);
    move(&d, 0, 40, 0);
    assert(t.stage == TARGET); /* left the target while held */
    move(&d, 0, 0, 1);
    move(&d, 0, 0, 0);
    assert(t.stage == PASSED);
    unsigned total = t.total;
    move(&d, -30, 20, 1);
    assert(observed.x == -30 && observed.y == 20 && observed.down && t.total == total);
    assert(!feed(&t, packet, t.layout.bytes - 1, &observed));
    assert(t.stage == STOPPED && t.reason == CHANGED);
    assert(!feed(&t, packet, t.layout.bytes, &observed));
}

static void start(void) {
    forget(&t);
    memset(packet, 0, sizeof(packet));
    assert(boot_fields(&t.layout, 4));
    assert(t.layout.count == 36);
    send();
    advance(&t);
}

static void axes(int duplicate) {
    start();
    for (int i = 0; i < 5; ++i) {
        packet[3] = 12;
        if (duplicate) packet[1] = 12;
        send();
    }
    advance(&t);
    packet[3] = packet[1] = 0;
    for (int i = 0; i < 5; ++i) {
        packet[0] = 249;
        send();
    }
    advance(&t);
    packet[0] = 0;
}

static void controls(void) {
    start();
    advance(&t);
    assert(t.stage == STOPPED && t.reason == SILENT);
    start();
    send();
    advance(&t);
    send();
    advance(&t);
    assert(t.stage == STOPPED && t.reason == SHORT);
    axes(1);
    assert(t.stage == STOPPED && t.reason == UNCLEAR);
    axes(0);
    assert(t.stage == PRESS);
    advance(&t);
    assert(t.stage == HOLD && t.extra);
    packet[2] = 0x90;
    send();
    packet[2] = 0;
    send();
    advance(&t);
    assert(t.stage == STOPPED && t.reason == WRONG_BUTTON);
    axes(0);
    packet[2] = 32;
    send();
    packet[2] = 0;
    send();
    advance(&t);
    assert(t.stage == HOLD);
    packet[2] = 32;
    send();
    packet[2] = 0;
    send();
    advance(&t);
    assert(t.stage == WEST && t.extra && t.layout.field[t.button].bit == 21);
    packet[3] = 8;
    for (int i = 0; i < 5; ++i) send();
    advance(&t);
    assert(t.stage == STOPPED && t.reason == BAD_DIRECTION);
    start();
    for (int i = 0; i <= MAX_SAMPLES; ++i) send();
    assert(t.stage == STOPPED && t.reason == EXCESS);
    forget(&t);
    assert(t.total == 0 && t.stage == QUIET && !t.layout.bytes && t.button == -1);
}

static void descriptors(void) {
    struct layout l;
    u8 d[] = {5, 13, 9, 5, 0xa1, 1, 0x75, 8, 0x95, 3, 0x81, 2, 0xc0};
    assert(touch_fields(&l, d, sizeof(d)) && l.id == 0 && l.bytes == 3);
    for (unsigned n = 0; n < sizeof(d); ++n) assert(!touch_fields(&l, d, n));
    d[3] = 4; /* Another Digitizers application. */
    assert(!touch_fields(&l, d, sizeof(d)));
    d[3] = 5;
    d[9] = 255;
    assert(!touch_fields(&l, d, sizeof(d)));
    d[9] = 3;
    d[7] = 0;
    assert(!touch_fields(&l, d, sizeof(d)));
    d[7] = 8;
    d[11] = 0;
    assert(!touch_fields(&l, d, sizeof(d)));
    d[11] = 2;
    u8 repeat[sizeof(d) * 2];
    memcpy(repeat, d, sizeof(d));
    memcpy(repeat + sizeof(d), d, sizeof(d));
    repeat[sizeof(d) + 3] = 4;
    assert(!touch_fields(&l, repeat, sizeof(repeat))); /* shared input ID */
    for (unsigned n = 0; n < 128; ++n) assert(!!boot_fields(&l, n) == (n >= 3 && n <= 8));
    /* Truncations, bad counts, reserved items and push/pop imbalance. */
    for (unsigned i = 0; i < sizeof(d); ++i) {
        int saved = d[i];
        for (unsigned b = 0; b < 256; ++b) {
            d[i] = b;
            if (!touch_fields(&l, d, sizeof(d))) continue;
            assert(l.count <= MAX_FIELDS && l.bytes <= MAX_PACKET);
            for (unsigned j = 0; j < l.count; ++j) {
                struct field f = l.field[j];
                assert(f.width > 0 && f.width <= 16 && f.bit + f.width <= l.bytes * 8);
            }
        }
        d[i] = saved;
    }
}

int main(void) {
    for (unsigned gap = 1; gap <= 32; ++gap)
        for (unsigned order = 0; order < 2; ++order)
            for (int h = -1; h <= 1; h += 2)
                for (int v = -1; v <= 1; v += 2) contact(gap, order, h, v);
    controls();
    descriptors();
    return 0;
}
