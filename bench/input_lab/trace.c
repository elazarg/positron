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
    word(io->reply->status, 8);
    word(io->reply->detail, 4);
    label(io->reply->step);
    label(io->reply->ownership);
}

/* Relative costs, never a deadline or a model input. Spacing is measured
 * at foreground delivery within a cue, not at the device or interrupt. */
static u64 per_ms, last, fastest, work, worst, choose;
u64 stamp(void) {
    u32 hi, lo;
    __asm__ volatile("lfence; rdtsc; lfence" : "=a"(lo), "=d"(hi) : : "memory");
    return (u64)hi << 32 | lo;
}
void clock_rate(struct services *bs) {
    u64 best = ~0ULL;
    for (int i = 0; i < 3; ++i) {
        u64 start = stamp();
        if (bs->stall(1000)) return;
        u64 cost = stamp() - start;
        if (cost < best) best = cost;
    }
    per_ms = best >= 100000 && best <= 10000000 ? best : 0;
}
void measured(u64 start, int advance) {
    u64 cost = stamp() - start;
    if (advance) {
        if (cost > choose) choose = cost;
        last = 0;
        return;
    }
    if (last && (!fastest || start - last < fastest)) fastest = start - last;
    last = start;
    work += cost;
    if (cost > worst) worst = cost;
}

void trace_start(const struct survey *survey, enum source source, int remote) {
    struct stream *s = &trace.stream;
    /* A local correlation label. No stability, secrecy or clock-rate assumption. */
    u64 tick = __builtin_ia32_rdtsc();
    s->id = (u32)(tick ^ (tick >> 32));
    last = fastest = work = worst = choose = 0;
    s->size = s->done = s->idle = trace.last.bytes = 0;
    s->cue = NO_CUE;
    trace.source = source;
    byte(source | (remote == 2 ? 64 : remote ? 128 : 0));
    word(survey->candidates, 2);
    word(survey->i2c, 2);
    for (int i = TOUCH; i < SOURCES; ++i) word(survey->found[i], 2);
    byte(survey->incomplete);
    for (int i = 0; i < LINKS; ++i) byte(survey->links[i]);
}

void trace_access(const struct trial *t, int ok) {
    byte(ok ? 0 : io->reply->denied ? io->reply->denied : 4);
    detail();
    if (!ok) {
        trace.stream.done = io->reply->denied != 5;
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
    if (t->adaptive) byte(0xf1); /* New cue vocabulary and candidate counts. */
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
    byte(cue(t));
    byte(t->reason);
    for (int i = 0; i < 2; ++i) {
        byte(t->axis[i] + 1);
        byte(t->sign[i] + 1);
    }
    byte(t->button + 1);
    byte(t->extra);
    word(t->total, 4);
    if (t->adaptive) {
        byte(t->choices[0]);
        byte(t->choices[1]);
    }
    word(trace.stream.idle, 4);
    word(io->reply->waiting, 4);
    word(io->reply->still, 4);
    word(io->reply->errors, 4);
    detail();
    trace.stream.cue = cue(t);
    if (t->stage >= PASSED && !trace.stream.done) {
        if (per_ms && work) {
            byte(0xf0);
            word(per_ms, 4);
            word(work, 8);
            word(worst, 8);
            word(fastest, 8);
            word(choose, 8);
        }
        if (!trace.stream.done) trace.stream.done = 1;
    }
}
