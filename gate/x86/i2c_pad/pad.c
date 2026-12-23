#include "pad.h"

static unsigned word(const u8 *p) { return p[0] | ((unsigned)p[1] << 8); }

static int transfer(struct pad_state *p, u8 *out, unsigned write, unsigned read) {
    struct pad_request r;
    r.count = 0;
    if (write) r.ops[r.count++] = (struct pad_op){0, write, out};
    if (read) r.ops[r.count++] = (struct pad_op){1, read, p->buffer};
    u64 status = 0;
    if (p->io->queue(p->io, 0, 0, &r, &status) || status) return 0;
    return r.count == !!write + (unsigned)!!read &&
           (!write || r.ops[0].length == write) && (!read || r.ops[!!write].length == read);
}

static int fetch(struct pad_state *p, unsigned reg, unsigned n) {
    u8 address[] = {reg, reg >> 8};
    return transfer(p, address, 2, n);
}

/* Feature GET / SET. The data register follows the optional extended ID. */
static int feature(struct pad_state *p, unsigned id, int value) {
    u8 cmd[11] = {p->command, p->command >> 8, 0x30 | (id < 15 ? id : 15), value < 0 ? 2 : 3};
    unsigned i = 4;
    if (id >= 15) cmd[i++] = id;
    cmd[i++] = p->data;
    cmd[i++] = p->data >> 8;
    if (value < 0) {
        if (!transfer(p, cmd, i, 4) || word(p->buffer) != 4 || p->buffer[2] != id) return -1;
        return p->buffer[3];
    }
    cmd[i++] = 4;
    cmd[i++] = 0;
    cmd[i++] = id;
    cmd[i++] = value;
    return transfer(p, cmd, i, 0);
}

int pad_close(struct pad_state *p) {
    p->ready = 0;
    if (p->restore & 2) {
        unsigned id = p->layout.switches;
        if (!feature(p, id, p->original_switches) ||
            feature(p, id, -1) != (int)p->original_switches) return 0;
        p->restore &= ~2u;
    }
    if (p->restore & 1) {
        unsigned id = p->layout.mode_id;
        if (!feature(p, id, p->original) || feature(p, id, -1) != (int)p->original) return 0;
        p->restore = 0;
    }
    p->io = 0;
    return 1;
}

int pad_open(struct pad_state *p, struct pad_io *io, unsigned reg) {
    if (!io || !io->queue || reg > 65535 || p->io) return 0;
    for (unsigned i = 0; i < sizeof(*p); ++i) ((volatile u8 *)p)[i] = 0;
    p->io = io;
    const u8 *b = p->buffer;
    if (!fetch(p, reg, 30) || word(b) != 30 || word(b+2) != 0x100) goto fail;
    unsigned n = word(b+4), report = word(b+6);
    p->maximum = word(b+10);
    p->command = word(b+16);
    p->data = word(b+18);
    if (!n || n > PAD_DESC || !report || !p->command || !p->data || p->command == p->data ||
        p->maximum > PAD_MAX || !fetch(p, report, n) || !pad_describe(&p->layout,b,n) ||
        p->maximum < p->layout.bytes + 2) goto fail;
    unsigned id = p->layout.mode_id;
    int old = feature(p, id, -1);
    if (old != 0 && old != 3) goto fail;
    p->original = old;
    if (old != 3) {
        p->restore = 1;
        if (!feature(p, id, 3) || feature(p, id, -1) != 3) goto fail;
    }
    if (p->layout.switches) {
        id = p->layout.switches;
        old = feature(p, id, -1);
        if (old < 0) goto fail;
        p->original_switches = old;
        if ((old & 3) != 3) {
            p->restore |= 2;
            if (!feature(p, id, old | 3) || feature(p, id, -1) != (old | 3)) goto fail;
        }
    }
    p->ready = 1;
    return 1;
fail:
    pad_close(p);
    return 0;
}

static unsigned get(const u8 *b, struct pad_field f) {
    unsigned result = 0;
    for (unsigned i = 0; i < f.width; ++i) {
        unsigned bit = f.bit + i;
        result |= ((b[bit / 8] >> (bit % 8)) & 1u) << i;
    }
    return result;
}

static int cancel(struct pad_state *p) {
    p->tracking = p->down = p->candidate = 0;
    p->blocked = 1;
    return PAD_CANCEL;
}

/* Carry signed fractions so short strokes accumulate. Lifts, including a
 * lift with zero X/Y, never supply coordinates or move the pointer. */
static int delta(int step, int range, int *fraction) {
    int scaled = 1280 * step + *fraction;
    *fraction = scaled % range;
    return scaled / range;
}

int pad_read(struct pad_state *p, u64 ms, struct pad_event *event) {
    *event = (struct pad_event){0};
    if (!p->ready) return PAD_CANCEL;
    if (!transfer(p, 0, 0, p->maximum)) {
        p->ready = 0;
        return cancel(p);
    }
    unsigned n = word(p->buffer);
    if (!n) p->ready = 0; /* Device reset. Rebind before resuming. */
    if (n < 3 || n > p->maximum) return cancel(p);
    const u8 *b = p->buffer + 2;
    const struct pad_layout *l = &p->layout;
    if (b[0] != l->id) return PAD_IDLE;
    if (n != l->bytes + 2) return cancel(p);
    unsigned count = get(b, l->count), button = get(b, l->button);
    const struct pad_finger *f = l->slot;
    if (count > 1 || button > 1) return cancel(p);
    unsigned active = count && get(b, f->tip);
    if (p->blocked) {
        if (!active && !button) p->blocked = 0;
        return PAD_IDLE;
    }
    if (button || p->down) p->candidate = 0;
    if (active) {
        int x = get(b, f->x), y = get(b, f->y);
        unsigned id = get(b, f->id);
        if (get(b, f->tip) != 1 || get(b, f->confidence) != 1 || id > f->id.high ||
            x > (int)f->x.high || y > (int)f->y.high || (p->tracking && id != p->finger))
            return cancel(p);
        if (!p->tracking) {
            p->tracking = 1;
            p->finger = id;
            p->candidate = !button && !p->down;
            p->since = ms;
            p->start_x = x;
            p->start_y = y;
            p->fraction_x = p->fraction_y = 0;
        } else {
            if (__builtin_abs(x-p->start_x)*100 > (int)f->x.high ||
                __builtin_abs(y-p->start_y)*100 > (int)f->y.high) p->candidate = 0;
            event->dx = delta(x-p->x, f->x.high, &p->fraction_x);
            event->dy = delta(y-p->y, f->y.high, &p->fraction_y);
        }
        p->x = x;
        p->y = y;
    } else {
        event->tap = p->candidate && ms - p->since <= 180 &&
                     (!count || get(b, f->id) == p->finger);
        p->tracking = p->candidate = 0;
    }
    int changed = event->dx || event->dy || event->tap || button != p->down;
    event->down = p->down = button;
    return changed ? PAD_EVENT : PAD_IDLE;
}
