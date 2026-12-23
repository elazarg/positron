/* Boot services own the local session. Only a confirmed driver action
 * can transfer control. The optional mouse stays resident across refreshes. */
#include "driver.h"

static struct request pointer_driver = {.operation = MOUSE};

static unsigned translate(struct key k) {
    static const unsigned scan[] = {0,   UP, DOWN, RIGHT,   LEFT,     HOME,
                                    END, 0,  DEL,  PAGE_UP, PAGE_DOWN};
    if (k.scan == 23 || k.code == 27) return 27;
    if (k.scan && k.scan < sizeof(scan) / sizeof(scan[0])) return scan[k.scan];
    if (k.code == '\r') return '\n';
    if (k.code == '\b' || k.code == '\t' || (k.code >= 32 && k.code <= 126)) return k.code;
    return 0;
}

static unsigned keyboard(struct system *s, struct desktop *d) {
    struct key k;
    if (!s->in || !s->in->read || s->in->read(s->in, &k)) return UNCHANGED;
    unsigned first = !d->key_seen;
    if (first)
        describe(&d->facts.card[KEYBOARD], WORKING, "KEY RECEIVED", "Input reached this workspace.");
    d->key_seen = 1;
    unsigned change = action(d, translate(k));
    return first && !change ? REDRAW : change;
}

static int limit(long long n, int extent) {
    if (n < 0) return 0;
    return n < extent ? (int)n : extent - 1;
}

static int coordinate(u64 value, u64 lo, u64 hi, unsigned n) {
    if (lo >= hi || value < lo || value > hi || hi - lo > 0xffffffff) return -1;
    return (int)(((value - lo) * (n - 1)) / (hi - lo));
}

static unsigned move(struct desktop *d, const struct display *g, struct cursor *c, int x, int y,
                     int down, unsigned source) {
    unsigned before = c->down;
    if (c->source != source) c->pressed = 0;
    c->source = source;
    if (c->shown && x == c->x && y == c->y && down == c->down) return UNCHANGED;
    c->x = x;
    c->y = y;
    c->down = down;
    c->shown = 1;
    if (!d->pointer_seen) {
        d->pointer_seen = 1;
        describe(&d->facts.card[POINTER], WORKING, "INPUT RECEIVED", "Click a card to inspect it.");
    }
    unsigned key = hit(d, g, x, y);
    if (!before && down) c->pressed = key;
    if (before && !down && key && key == c->pressed) {
        unsigned change = action(d, key);
        if (change) return change;
    }
    return REDRAW;
}

/* Simple Pointer shares the Mode slot with Absolute Pointer. Only the
 * first two UINT64s are needed here, in counts per millimetre. */
struct resolution { u64 x, y; };
static struct resolution counts(const struct pointer *p) {
    struct resolution r = {0};
    if (p && p->range) __builtin_memcpy(&r, p->range, sizeof(r));
    return r;
}

/* Eight logical pixels per mm. Retain signed subpixel motion between polls. */
static long long travel(int delta, u64 units, unsigned axis, unsigned source) {
    static long long fraction[2];
    static u64 previous[2];
    if (source != 2 || previous[axis] != units) fraction[axis] = 0;
    previous[axis] = units;
    if (!units || units > 0xffffffff) return delta;
    long long scaled = 8LL * delta + fraction[axis];
    fraction[axis] = scaled % (long long)units;
    return scaled / (long long)units;
}

static unsigned pointer(struct machine *m, struct desktop *d, struct cursor *c) {
    struct display *g = &m->screen;
    struct pointer *p = m->absolute;
    struct absolute a;
    if (p && p->read && p->range && !p->read(p, &a)) {
        int x = coordinate(a.x, p->range->x, p->range->end_x, g->width);
        int y = coordinate(a.y, p->range->y, p->range->end_y, g->height);
        if (x >= 0 && y >= 0 && (a.buttons & 1 || c->source == 1)) {
            unsigned change =
                move(d, g, c, limit(((long long)x - g->left) / (int)g->scale, g->w),
                     limit(((long long)y - g->top) / (int)g->scale, g->h), a.buttons & 1, 1);
            if (change) return change;
        }
    }
    p = m->relative;
    struct relative r;
    unsigned change = UNCHANGED;
    if (p && p->read && !p->read(p, &r) && (r.x || r.y || r.left || c->source == 2)) {
        struct resolution units = counts(p);
        change = move(d, g, c, limit(c->x + travel(r.x, units.x, 0, c->source), g->w),
                      limit(c->y + travel(r.y, units.y, 1, c->source), g->h), !!r.left, 2);
    }
    for (unsigned i = 0; pointer_driver.mouse.report && i < 32 && change < REFRESH; ++i) {
        int status = pointer_driver.mouse.report(&r);
        if (!status) break;
        if (status < 0) {
            if (c->source == 3) {
                c->pressed = c->down = 0;
                change = REDRAW;
            }
            break;
        }
        /* Absolute USB samples use the same physical margins as firmware input. */
        long long x = (long long)c->x + r.x, y = (long long)c->y + r.y;
        if (status == USB_POSITION) {
            x = ((long long)coordinate(r.x, 0, 65535, g->width) - g->left) / g->scale;
            y = ((long long)coordinate(r.y, 0, 65535, g->height) - g->top) / g->scale;
        }
        unsigned result = move(d, g, c, limit(x, g->w), limit(y, g->h), !!r.left, 3);
        if (result > change) change = result;
    }
    return change;
}

static void *clock_event(struct services *bs) {
    void *timer = 0;
    if (!bs->event || !bs->set_timer || !bs->wait || !bs->close ||
        bs->event(0x80000000, 0, 0, 0, &timer) || !timer)
        return 0;
    if (!bs->set_timer(timer, 1, 160000)) return timer; /* every 16 ms */
    bs->close(timer);
    return 0;
}

static struct machine machine;
static struct desktop desktop;
static struct inventory sample;
static struct cursor cursor;

static void refresh(struct system *s) {
    discover(s, &machine, &sample);
    observe(&desktop, &sample);
    cursor = (struct cursor){.x = (int)machine.screen.w / 2, .y = (int)machine.screen.h / 2};
}

static void bind_pointer(struct services *bs, void *image) {
    if (!machine.screen.gop) {
        desktop.mouse_driver = NO_GRAPHICS;
        return;
    }
    struct mouse_api *api = &pointer_driver.mouse;
    if (!api->bind) {
        desktop.mouse_driver = run_driver(bs, image, &pointer_driver);
        if (desktop.mouse_driver != PRESENT) {
            *api = (struct mouse_api){0};
            return;
        }
    }
    int kind = api->bind();
    desktop.mouse_driver = kind ? IN_USE : PRESENT;
    if (desktop.mouse_driver == IN_USE)
        describe(&desktop.facts.card[POINTER], REPORTED,
                 kind == USB_POSITION ? "USB ABSOLUTE" : "USB BOOT MOUSE",
                 "Waiting for a pointer report.");
}

static void dashboard(struct services *bs, void *image, unsigned operation) {
    /* Keep the freestanding build independent of an out-of-line memset. */
    struct request r;
    for (unsigned i = 0; i < sizeof(r); ++i) ((volatile u8 *)&r)[i] = 0;
    r.operation = operation;
    r.machine = &machine;
    desktop.pack = run_driver(bs, image, &r);
    for (unsigned i = 0; i < sizeof(r.hardware); ++i)
        desktop.hardware[i] = r.hardware[i];
    for (unsigned i = 0; i < sizeof(r.support); ++i)
        desktop.support[i] = r.support[i];
}

u64 efi_main(void *image, struct system *s) {
    if (!image || !s || s->header.signature != 0x5453595320494249ULL ||
        s->header.size < sizeof(*s) || !s->bs || s->bs->header.signature != 0x56524553544f4f42ULL ||
        s->bs->header.size < sizeof(*s->bs))
        return UNSUPPORTED;
    struct services *bs = s->bs;
    refresh(s);
    if (!machine.screen.gop && (!s->out || !s->out->show)) return UNSUPPORTED;
    if (bs->watchdog && bs->watchdog(0, 0x10000, 0, 0)) return UNSUPPORTED;
    if (s->out && s->out->cursor) s->out->cursor(s->out, 0);
    void *timer = clock_event(bs);
    struct mouse_api *api = &pointer_driver.mouse;
    int fresh = 1;
    unsigned change = REDRAW;
    for (;;) {
        if (change == REFRESH) {
            refresh(s);
            fresh = 1;
        }
        if (fresh) bind_pointer(bs, image);
        if (change == INSPECT || (fresh && desktop.view == DRIVERS)) dashboard(bs, image, PROBE);
        if (change == START) {
            /* The second program owns its devices. Stop any live interrupt
             * transfer first. If it returns, rebuild the local view. */
            if (!api->stop || api->stop())
                dashboard(bs, image, SWITCH);
            else
                desktop.pack = REFUSED;
            unsigned result = desktop.pack;
            if (api->changed) api->changed();
            refresh(s);
            desktop.pack = result;
            bind_pointer(bs, image);
            fresh = 1;
        }
        if (change) {
            if (machine.screen.gop && !graphics_view(&machine.screen, &desktop, &cursor, fresh)) {
                machine.screen.gop = 0;
                desktop.mouse_driver = NO_GRAPHICS;
                describe(&desktop.facts.card[DISPLAY], WORKING, "TEXT CONSOLE",
                         "Graphics transfer failed.");
            }
            if (!machine.screen.gop) text_view(s->out, &desktop);
            fresh = 0;
        }
        u64 which;
        if (timer && bs->wait(1, &timer, &which)) {
            bs->close(timer);
            timer = 0;
        }
        if (!timer && bs->stall) bs->stall(16000);
        change = api->changed && api->changed() ? REFRESH : keyboard(s, &desktop);
        if (change) cursor.pressed = 0;
        if (change < REFRESH && machine.screen.gop) {
            unsigned mouse = pointer(&machine, &desktop, &cursor);
            if (mouse > change) change = mouse;
        }
    }
}
