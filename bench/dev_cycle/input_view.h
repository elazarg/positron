/* Private to the development entry. Sample the same three input sources
 * while the map is paused. No event can select a card during this test. */
#include "main.c"
#include "graphics.c"

enum { POSITION, MOTION, USB_INPUT, SOURCES, CONTACTS = 4 };
struct xy { u64 x, y; };
struct distinct { u64 values[10]; unsigned count; };
struct stream {
    struct distinct x, y;
    unsigned reports, buttons, errors, relative, present;
    struct xy last, low, high, nonzero;
};
struct contact { unsigned source, released, relative; struct xy start, end; };
static struct stream streams[SOURCES];
static struct contact recent[CONTACTS];
static unsigned presses;
static struct input *console;
static struct services *firmware;
static void trace_frame(unsigned w, unsigned h, const char *title) {
    rect(0, 0, w, h, BG);
    logo(14, 7);
    text(&s, 57, 12, 2, WHITE, "POSITRON");
    label(184, 16, CYAN, title);
    rect(16, 37, w - 32, 1, EDGE);
    rect(16, h - 32, w - 32, 1, EDGE);
    label(w - 129, h - 20, CYAN, "ESC   Return to map");
}
#include "i2c_view.h"

static void clear_trace(void) {
    for (unsigned i = 0; i < sizeof(streams); ++i) ((volatile u8 *)streams)[i] = 0;
    presses = 0;
}

static void distinct_value(struct distinct *axis, u64 value) {
    if (axis->count > 10) return;
    for (unsigned i = 0; i < axis->count; ++i)
        if (value == axis->values[i]) return;
    if (axis->count < 10) axis->values[axis->count] = value;
    ++axis->count;
}

/* Sign-bit bias puts signed movement in unsigned order. Positions stay u64. */
static u64 order(u64 value, int relative) {
    return relative ? (u32)value ^ 0x80000000u : value;
}

static void sample_input(unsigned source, int relative, struct xy point, unsigned buttons) {
    struct stream *p = &streams[source];
    distinct_value(&p->x, point.x);
    distinct_value(&p->y, point.y);
    p->relative = relative;
    u64 x = order(point.x, relative), y = order(point.y, relative);
    if (!p->reports || x < order(p->low.x, relative)) p->low.x = point.x;
    if (!p->reports || y < order(p->low.y, relative)) p->low.y = point.y;
    if (!p->reports || x > order(p->high.x, relative)) p->high.x = point.x;
    if (!p->reports || y > order(p->high.y, relative)) p->high.y = point.y;
    ++p->reports;
    p->last = point;
    if (point.x || point.y) p->nonzero = point;
    if ((buttons & 1) && !(p->buttons & 1)) {
        if (presses < CONTACTS) ++presses;
        for (unsigned i = presses - 1; i; --i) recent[i] = recent[i - 1];
        recent[0] = (struct contact){source, 0, relative, point, {0}};
    } else if (!(buttons & 1) && (p->buttons & 1)) {
        for (unsigned i = 0; i < presses; ++i) {
            if (recent[i].source != source || recent[i].released) continue;
            recent[i].released = 1;
            recent[i].end = point;
            break;
        }
    }
    p->buttons = buttons;
}

static void collect(int held) {
    struct pointer *a = machine.absolute, *r = machine.relative;
    struct absolute point = {0};
    struct relative delta = {0};
    streams[POSITION].present = a && a->read;
    streams[MOTION].present = r && r->read;
    streams[USB_INPUT].present = desktop.mouse_driver == IN_USE;
    if (a && a->read && !a->read(a, &point) && !held)
        sample_input(POSITION, 0, (struct xy){point.x, point.y}, point.buttons);
    if (r && r->read && !r->read(r, &delta) && !held)
        sample_input(MOTION, 1, (struct xy){delta.x, delta.y}, !!delta.left | (!!delta.right << 1));
    for (unsigned i = 0; pointer_driver.mouse.report && i < 32; ++i) {
        int status = pointer_driver.mouse.report(&delta);
        if (!status) break;
        if (held) continue;
        if (status < 0) { ++streams[USB_INPUT].errors; break; }
        sample_input(USB_INPUT, status != USB_POSITION, (struct xy){delta.x, delta.y}, delta.left);
    }
}

static const char *const names[] = {"EFI POSITION", "EFI MOVEMENT", "USB DRIVER"};

static void number(struct line *line, u64 value, int relative) {
    int negative = relative && (int)value < 0;
    if (negative) append(line, "-");
    digits(line, negative ? (u64)-(long long)(int)value : value, 0);
}

static void pair_at(unsigned x, unsigned y, u32 color, struct xy pair, int relative) {
    struct line line = {0};
    number(&line, pair.x, relative);
    append(&line, "   ");
    number(&line, pair.y, relative);
    if (line.size > 24) label(x, y, AMBER, "Outside display range");
    else label(x, y, color, line.text);
}

static void variety(unsigned x, unsigned y, unsigned n) {
    if (n > 10) label(x, y, GREEN, "10+");
    else decimal(&s, x, y, n);
}

static int trace_view(int held) {
    const struct display *g = &machine.screen;
    unsigned w = g->w, h = g->h, gap = (w - 24) / 3;
    trace_frame(w, h, "POINTER TRACE   /   RAM ONLY");
    label(w - 74, 16, held ? AMBER : GREEN, held ? "HELD" : "LIVE");
    label(16, 49, WHITE, "Move, lift, click near corners.");
    struct resolution r = counts(machine.relative);
    label(252, 49, SOFT, "EFI counts/mm X Y");
    pair_at(370, 49, WHITE, (struct xy){r.x, r.y}, 0);
    unsigned y = 69, pane = (h - 146) / 2;
    for (unsigned i = 0; i < SOURCES; ++i) {
        const struct stream *p = &streams[i];
        unsigned x = 16 + gap * i;
        frame(x, y, gap - 8, pane, p->reports ? CYAN : EDGE, PANEL);
        x += 10;
        label(x, y + 10, CYAN, names[i]);
        if (!p->reports) {
            label(x, y + 31, SOFT, p->present ? "No reports" : "Not available");
            continue;
        }
        unsigned pos = decimal(&s, x, y + 26, p->reports);
        label(pos + 6, y + 26, SOFT, p->relative ? "REL" : "ABS");
        label(x + gap - 110, y + 26, SOFT, "Buttons");
        decimal(&s, x + gap - 56, y + 26, p->buttons);
        const struct xy values[] = {p->last, p->nonzero, p->low, p->high};
        const char *const tags[] = {"Now", "Nonzero", "Min", "Max"};
        for (unsigned j = 0; j < 4; ++j) {
            unsigned row = y + 42 + j * ((pane - 70) / 3);
            label(x, row, SOFT, tags[j]);
            pair_at(x + 48, row, WHITE, values[j], p->relative);
        }
        label(x, y + pane - 16, SOFT, "Distinct   X        Y");
        variety(x + 80, y + pane - 16, p->x.count);
        variety(x + 134, y + pane - 16, p->y.count);
    }
    y += pane + 12;
    struct extent *range = machine.absolute ? machine.absolute->range : 0;
    label(16, y, SOFT, "EFI ABS bounds");
    if (range) {
        pair_at(129, y, WHITE, (struct xy){range->x, range->y}, 0);
        label(298, y, SOFT, "to");
        pair_at(326, y, WHITE, (struct xy){range->end_x, range->end_y}, 0);
    } else label(129, y, SOFT, "Unavailable");
    if (streams[USB_INPUT].errors) label(w - 119, y, AMBER, "USB input loss");
    y += 24;
    rect(16, y - 7, w - 32, 1, EDGE);
    label(16, y, CYAN, "NEWEST FIRST");
    label(w / 3, y, CYAN, "PRESS    X   Y");
    label(2 * w / 3, y, CYAN, "RELEASE  X   Y");
    if (!presses) label(16, y + 21, SOFT, "Waiting for a primary press.");
    for (unsigned i = 0; i < presses; ++i) {
        const struct contact *c = &recent[i];
        unsigned row = y + (i + 1) * ((h - y - 54) / 4);
        label(16, row, WHITE, names[c->source]);
        pair_at(w / 3, row, WHITE, c->start, c->relative);
        if (c->released) pair_at(2 * w / 3, row, WHITE, c->end, c->relative);
        else label(2 * w / 3, row, AMBER, "Pending");
    }
    label(16, h - 20, CYAN, held ? "SPACE   Resume" : "SPACE   Hold");
    label(177, h - 20, SOFT, "R   Clear");
    label(292, h - 20, CYAN, "I   I2C inventory");
    return present(g, 0);
}

static u64 trace_key(struct input *in, struct key *key) {
    (void)in;
    u64 status = console->read(console, key);
    if (status || desktop.view != MAP || !machine.screen.gop ||
        (key->code != 't' && key->code != 'T')) return status;
    clear_trace();
    int held = 0, paint = 1, buses = 0;
    for (unsigned tick = 0;; ++tick) {
        if (pointer_driver.mouse.changed && pointer_driver.mouse.changed()) break;
        if (!console->read(console, key)) {
            unsigned code = translate(*key);
            if (code == 27 || code == 't' || code == 'T') break;
            if (code == 'i' || code == 'I') buses = !buses;
            if (!buses && (code == 'r' || code == 'R')) {
                clear_trace();
                held = 0;
            }
            if (!buses && code == ' ') held = !held;
            paint = !buses || code == 'i' || code == 'I' || code == 'r' || code == 'R';
        }
        /* Keep draining reports while held so they cannot enter a new sample. */
        collect(held || buses);
        if (buses && paint && !i2c_view()) break;
        if (!buses && (paint || (!held && !(tick % 6))) && !trace_view(held)) break;
        paint = 0;
        firmware->stall(16000);
    }
    *key = (struct key){.code = 'r'};
    return 0;
}

/* Give only our workspace a private keyboard adapter. The actual UEFI
 * console and system table are untouched. */
static u64 workspace(void *image, struct system *system) {
    console = system->in;
    firmware = system->bs;
    if (!console || !console->read || !firmware->stall) return efi_main(image, system);
    struct input input = {.read = trace_key};
    struct system local;
    __builtin_memcpy_inline(&local, system, sizeof(local));
    local.in = &input;
    return efi_main(image, &local);
}
