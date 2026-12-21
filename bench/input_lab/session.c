/* MOUSE.DRV ABI. Bind runs in the foreground after StartImage returns.
 * The unmodified portable map remains available on every failure. */
#include "input.h"

static struct system *host;
static struct session state;
static int live, dropped;

static int reset(void) {
    live = 0;
    if (!detach()) return 0;
    forget(&state.trial);
    state.source = MENU;
    state.notice = 0;
    return 1;
}

static int poll(struct motion *m) {
    struct packet p;
    int status = receive(&p);
    if (status < 0) refuse(&state.trial, CHANGED);
    if (status <= 0) return status;
    return 1 + feed(&state.trial, p.data, p.bytes, m);
}

static int practice(void) {
    struct services *bs = host->bs;
    struct input *keys = host->in;
    struct trial *t = &state.trial;
    dropped = 0;
    if (!reset() || !keys || !keys->read || !bs->stall) return 0;
    inspect(&state.survey);
    int paint = 1, fresh = 1;
    for (;;) {
        if (paint && !render(host, &state, fresh)) break;
        paint = fresh = 0;
        bs->stall(12000);
        if (state.source && t->stage != STOPPED) {
            for (unsigned i = 0; i < 64; ++i) {
                struct motion m;
                enum stage before = t->stage;
                int result = poll(&m);
                if (!result) break;
                paint |= before != PASSED || t->stage == STOPPED;
                if (t->stage == STOPPED || t->stage != before) break;
            }
        }
        struct key key;
        if (keys->read(keys, &key)) continue;
        if (key.scan == 23 || key.code == 27) break;
        if (key.code == 'r' || key.code == 'R') {
            if (!reset()) break;
            inspect(&state.survey);
        } else if (state.source == MENU && key.code >= '1' && key.code <= '4') {
            enum source kind = key.code - '0';
            state.notice = begin(kind, t);
            if (!state.notice) state.source = kind;
        } else if (state.source && key.code == '\r') {
            if (t->stage == PASSED) {
                if (paint) continue;               /* Show the verdict before allowing handoff. */
                if (state.source >= SIMPLE) break; /* Firmware owns this pointer. */
                if (!valid() || t->records[t->button].last)
                    refuse(t, CHANGED);
                else {
                    live = 1;
                    t->fresh = 1;
                    return state.source == USB_RAW;
                }
            } else
                advance(t);
        } else
            continue;
        paint = 1;
    }
    reset();
    return 0;
}

static int read_motion(struct relative *r) {
    if (!live) return 0;
    struct motion m;
    int status = poll(&m);
    if (!status) return 0;
    if (status == 2 && valid()) {
        *r = (struct relative){m.x, m.y, 0, m.down, 0};
        return 1;
    }
    live = 0;
    dropped = 1;
    return -1;
}

static int changed(void) {
    return dropped;
}

u64 mouse_main(void *image, struct system *s) {
    struct request *r = request(image, s);
    if (!r || r->operation != MOUSE || host) return UNSUPPORTED;
    host = s;
    setup(s->bs, image);
    r->mouse = (struct mouse_api){practice, changed, read_motion, reset};
    r->result = PRESENT;
    return 0;
}
