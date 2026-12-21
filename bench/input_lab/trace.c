/* Record the exact byte strings passed to feed, plus cue boundaries and
 * decisions. Silence is counted. Only the foreground loop writes here. */
#include "input.h"

struct trace trace;
struct observer *sink;

static void byte(unsigned v) {
    struct stream *s = &trace.stream;
    if (s->size < sizeof(s->data))
        s->data[s->size++] = v;
    else
        s->done = 2;
}
static void word(u64 v, unsigned n) {
    while (n--) {
        byte(v);
        v >>= 8;
    }
}
static void label(const char *p) {
    while (p && *p) byte(*p++);
    byte(0);
}
static void detail(void) {
    word(diagnostic.status, 8);
    word(diagnostic.detail, 4);
    label(diagnostic.step);
    label(diagnostic.ownership);
}

void trace_start(const struct survey *survey, enum source source, int remote) {
    struct stream *s = &trace.stream;
    /* A local correlation label. No stability, secrecy or clock-rate assumption. */
    u64 tick = __builtin_ia32_rdtsc();
    s->id = (u32)(tick ^ (tick >> 32));
    s->size = s->done = s->idle = trace.last.bytes = 0;
    s->cue = NO_CUE;
    trace.source = source;
    byte(source | (remote ? 128 : 0));
    word(survey->candidates, 2);
    word(survey->i2c, 2);
    for (int i = TOUCH; i < SOURCES; ++i) word(survey->found[i], 2);
    byte(survey->incomplete);
    for (int i = 0; i < LINKS; ++i) byte(survey->links[i]);
}

void trace_access(const struct trial *t, int ok) {
    byte(ok ? 0 : diagnostic.denied ? diagnostic.denied : 4);
    detail();
    if (!ok) {
        trace.stream.done = 1;
        return;
    }
    trace.stream.cue = QUIET;
    /* USB fields are derived from the first packet length at both ends. */
    const struct layout *l = &t->layout;
    byte(l->bytes);
    byte(l->count);
    byte(l->id);
    for (unsigned i = 0; i < l->count; ++i) {
        struct field f = l->field[i];
        word(f.bit, 2);
        byte(f.width | f.relative << 5 | f.negative << 6);
    }
}

void trace_packet(const struct packet *p) {
    byte(p->bytes);
    trace.last.bytes = p->bytes;
    for (unsigned i = 0; i < p->bytes; ++i) {
        byte(p->data[i]);
        trace.last.data[i] = p->data[i];
    }
}

void trace_decision(const struct trial *t, unsigned cause) {
    if (trace.stream.done) return;
    byte(128 + cause);
    byte(t->stage);
    byte(t->reason);
    for (int i = 0; i < 2; ++i) {
        byte(t->axis[i] + 1);
        byte(t->sign[i] + 1);
    }
    byte(t->button + 1);
    byte(t->extra);
    word(t->total, 4);
    word(trace.stream.idle, 4);
    word(diagnostic.waiting, 4);
    word(diagnostic.still, 4);
    word(diagnostic.errors, 4);
    detail();
    trace.stream.cue = t->stage;
    if (t->stage >= PASSED && !trace.stream.done) trace.stream.done = 1;
}
