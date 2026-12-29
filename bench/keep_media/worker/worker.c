/* One offline request. Only the owner sees both the answer and the live draft. */
#include "worker.h"
#include "keep.h"

enum phase { EMPTY, ASKED, RUNNING, CHECKED, CHANGED, FAILED };
enum method { FULL, EXTEND };
struct totals {
    unsigned characters, lines;
};
struct choice {
    unsigned long long turn;
    enum method method;
};
struct reply {
    struct choice action;
    struct totals value;
};
struct owner {
    struct note snapshot;
    struct totals counted;
    struct choice issued;
    enum phase phase;
    int append;
    char line[79];
};

/* Offer a suffix count only for an exact extension of a checked input.
 * The old result can help with a new request after it disappears from view. */
static int request(struct owner *o, const struct note *draft) {
    int cached = o->phase == CHECKED || o->phase == CHANGED;
    o->phase = FAILED;
    if (draft->size > MAX_TEXT || o->issued.turn == ~0ULL) return 0;
    for (unsigned i = 0; i < draft->size; ++i) {
        char c = draft->text[i];
        if (c != '\n' && (c < ' ' || c > '~')) return 0;
    }
    o->append = cached && o->snapshot.size && o->snapshot.size < draft->size &&
                same_revision(&o->snapshot, draft->text, o->snapshot.size);
    for (unsigned i = 0; i < draft->size; ++i)
        o->snapshot.text[i] = draft->text[i];
    o->snapshot.size = draft->size;
    ++o->issued.turn;
    o->phase = ASKED;
    return 1;
}

/* The worker sees only the turn and the offered alternative. */
static struct choice choose(unsigned long long turn, int append) {
    return (struct choice){turn, append ? EXTEND : FULL};
}

/* Each byte after LF starts a new logical line. A suffix can continue
 * the previous line, including when its first byte ends that line. */
static struct totals count(const struct note *n, struct totals value) {
    for (unsigned i = value.characters; i < n->size; ++i) {
        value.lines += !i || n->text[i - 1] == '\n';
        ++value.characters;
    }
    return value;
}

static int dispatch(struct owner *o, struct choice p, struct reply *out) {
    if (o->phase != ASKED || p.turn != o->issued.turn ||
        (p.method != FULL && !(p.method == EXTEND && o->append)))
        return 0;
    o->issued = p;
    o->phase = RUNNING;
    struct totals base = p.method == FULL ? (struct totals){0} : o->counted;
    *out = (struct reply){p, count(&o->snapshot, base)};
    return 1;
}

#define HELP "F6  Count draft"
_Static_assert(MAX_TEXT <= 9999 && sizeof(HELP "    9999 characters / 9999 lines"
                                              "    Checked locally (extended)") <= 79,
               "Reserve space for the longest checked result");

static char *put(char *p, const char *text) {
    while (*text) *p++ = *text++;
    return p;
}

static char *amount(char *p, unsigned n, const char *unit) {
    unsigned d = 1;
    while (d <= n / 10) d *= 10;
    do {
        *p++ = (char)('0' + n / d % 10);
        d /= 10;
    } while (d);
    p = put(p, unit);
    if (n != 1) *p++ = 's';
    return p;
}

/* Independently count LF terminators and a possible final unterminated
 * line. A wrong answer consumes its turn. An old one cannot consume a new turn. */
static int finish(struct owner *o, const struct note *draft, struct reply r) {
    if (o->phase != RUNNING || r.action.turn != o->issued.turn ||
        r.action.method != o->issued.method)
        return 0;
    o->phase = FAILED;
    if (!same_revision(&o->snapshot, draft->text, draft->size)) return 0;
    unsigned lines = draft->size && draft->text[draft->size - 1] != '\n';
    for (unsigned i = 0; i < draft->size; ++i)
        lines += draft->text[i] == '\n';
    if (r.value.characters != draft->size || r.value.lines != lines) return 0;
    o->counted = r.value;
    char *p = put(o->line, HELP "    ");
    p = amount(p, r.value.characters, " character");
    p = amount(put(p, " / "), r.value.lines, " line");
    p = put(p, "    Checked locally ");
    *put(p, o->issued.method == FULL ? "(full)" : "(extended)") = 0;
    o->phase = CHECKED;
    return 1;
}

static void edited(struct owner *o) {
    o->phase = o->phase == CHECKED || o->phase == CHANGED ? CHANGED : EMPTY;
}

const char *worker_step(const struct note *draft, unsigned scan, unsigned changed) {
    static struct owner o;
    if (changed || (o.phase == CHECKED && !same_revision(&o.snapshot, draft->text, draft->size)))
        edited(&o);
    if (scan == 16 && request(&o, draft)) { /* F6 */
        struct reply r;
        if (dispatch(&o, choose(o.issued.turn, o.append), &r))
            finish(&o, draft, r);
    }
    if (o.phase == CHECKED) return o.line;
    if (o.phase == CHANGED) return HELP "    Draft changed. Count again.";
    if (o.phase == EMPTY) return HELP;
    return HELP "    Could not verify count.";
}
