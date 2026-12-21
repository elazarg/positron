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
    state.paused = state.watching = state.page = state.detail = 0;
    state.notice = 0;
    return 1;
}

static void rescan(void) {
    inspect(&state.survey);
    if (sink) sink->inventory(state.survey.links);
    trace_start(&state.survey, MENU, 0);
}

static void link_to_peer(int on) {
    state.link_error = sink ? sink->connect(on) : "No monitor service.";
    state.linked = on && !state.link_error;
}

static int poll(struct motion *m) {
    struct packet p;
    int status = receive(&p);
    if (status < 0) refuse(&state.trial, CHANGED);
    int recording = !live && !trace.stream.done;
    if (recording && status == 0) ++trace.stream.idle;
    if (recording && status < 0) trace_decision(&state.trial, 2);
    if (status <= 0) return status;
    if (recording) trace_packet(&p);
    u64 start = recording ? stamp() : 0;
    int result = feed(&state.trial, p.data, p.bytes, m);
    if (recording) measured(start, 0);
    if (recording && state.trial.stage >= PASSED) trace_decision(&state.trial, 1);
    return 1 + result;
}

static void repaint(void) {
    render(host, &state, 0);
}

static int practice(void) {
    struct services *bs = host->bs;
    struct input *keys = host->in;
    struct trial *t = &state.trial;
    dropped = 0;
    if (!reset() || !keys || !keys->read || !bs->stall) return 0;
    state.link_error = 0;
    clock_rate(bs);
    rescan();
    struct companion *peer = sink ? sink->peer : 0;
    if (peer) peer->repaint = repaint;
    unsigned tick = 0;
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
        ++tick;
        if (state.watching && !state.paused && tick % 12 == 0) {
            if (++state.page * CHUNK >= trace.stream.size) state.page = 0;
            paint = 1;
        }
        struct key key;
        int remote = 0;
        if (keys->read(keys, &key)) {
            if (peer && peer->active) {
                const char *last = peer->label;
                int code = sink->service(&trace.stream);
                paint |= last != peer->label;
                if (!code) continue;
                remote = 2;
                key = (struct key){0, code};
            } else {
                if (!state.linked || tick % 3) continue;
                int code = sink->exchange(&trace.stream);
                if (code < 0) {
                    link_to_peer(0);
                    state.link_error = "USB link lost. Use L to retry.";
                    paint = 1;
                }
                if (code <= 0) continue;
                remote = 1;
                key = (struct key){0, code};
            }
        }
        if (key.scan == 23 || key.code == 27) break;
        if (state.watching && key.code == ' ') {
            if (state.paused && ++state.page * CHUNK >= trace.stream.size) state.page = 0;
            state.paused = 1;
        } else if (key.code == 'r' || key.code == 'R') {
            if (!reset()) break;
            rescan();
        } else if (peer &&
                   (key.code == 'b' || key.code == 'B' || key.code == 'a' || key.code == 'A')) {
            if (state.linked) link_to_peer(0);
            state.link_error = 0;
            peer->power(peer->active ? 0 : key.code == 'a' || key.code == 'A' ? 2 : 1);
        } else if (key.code == 'l' || key.code == 'L') {
            if (peer && peer->active && state.watching) peer->power(0);
            if (state.linked || state.watching)
                link_to_peer(!state.linked);
            else
                state.watching = 1;
        } else if (key.code == 't' || key.code == 'T') {
            state.link_error = 0;
            state.watching = !state.watching;
            state.paused = state.detail = state.page = tick = 0;
        } else if (state.source == MENU && (key.code == 'i' || key.code == 'I')) {
            state.watching = 0;
            if (!state.detail) describe_i2c(bs, &state.survey);
            state.detail =
                state.detail && state.detail * 2 >= state.survey.shown ? 0 : state.detail + 1;
        } else if (state.source == MENU && key.code >= '1' && key.code <= '4') {
            enum source kind = key.code - '0';
            state.paused = state.detail = state.page = tick = 0;
            trace_start(&state.survey, kind, remote);
            state.notice = begin(kind, t);
            trace_access(t, !state.notice);
            if (!state.notice) state.source = kind;
        } else if (state.source && key.code == '\r') {
            if (t->stage == PASSED) {
                if (paint || state.watching)
                    continue;                      /* Show the verdict before allowing handoff. */
                if (state.source >= SIMPLE) break; /* Firmware owns this pointer. */
                if (!valid() || t->records[t->button].last)
                    refuse(t, CHANGED);
                else {
                    if (state.linked) link_to_peer(0);
                    if (peer && peer->active) peer->power(0);
                    live = 1;
                    t->fresh = 1;
                    return state.source == USB_RAW;
                }
            } else if (t->stage < TARGET) {
                u64 start = stamp();
                advance(t);
                measured(start, 1);
                trace_decision(t, remote ? 2 + remote : 0);
                if (t->stage == TARGET) state.watching = 0;
            }
        } else
            continue;
        paint = 1;
    }
    if (state.linked) link_to_peer(0);
    if (peer && peer->active) peer->power(0);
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
    struct loaded *child = interface(s->bs, image, &loaded_id);
    if (child) sink = interface(s->bs, child->parent, &observer_id);
    setup(s->bs, image);
    r->mouse = (struct mouse_api){practice, changed, read_motion, reset};
    r->result = PRESENT;
    return 0;
}
