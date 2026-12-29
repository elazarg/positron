/* Hosted re-execution of the original rule. The input is a checked
 * projection of the transcript, never executable code or a firmware request. */
#include "trial.h"
#include <stdio.h>
#include <stdlib.h>

static unsigned next(void) {
    int c = getchar();
    if (c == EOF) exit(2);
    return (unsigned)c;
}
static unsigned word(unsigned n) {
    unsigned result = 0;
    for (unsigned i = 0; i < n; i++) result |= next() << (8 * i);
    return result;
}
static int check(const struct trial *t) {
    if (next() != cue(t) || next() != t->reason) return 0;
    for (int i = 0; i < 2; i++) {
        if (next() != (unsigned)(t->axis[i] + 1) || next() != (unsigned)(t->sign[i] + 1)) return 0;
    }
    return next() == (unsigned)(t->button + 1) && next() == (unsigned)t->extra &&
           word(4) == t->total &&
           (!t->adaptive || (next() == t->choices[0] && next() == t->choices[1]));
}

int main(void) {
    struct trial t;
    forget(&t);
    t.adaptive = next();
    if (t.adaptive > 1) return 2;
    struct layout *l = &t.layout;
    l->bytes = next();
    l->count = next();
    l->id = next();
    if (l->bytes > MAX_PACKET || l->count > MAX_FIELDS || (!l->bytes) != (!l->count)) return 2;
    for (unsigned i = 0; i < l->count; ++i) {
        unsigned bit = word(2), flags = next(), width = flags & 31;
        if (!width || width > 16 || bit + width > 8 * l->bytes || flags >= 128) return 2;
        l->field[i] = (struct field){bit, width, (flags >> 5) & 1, (flags >> 6) & 1};
    }
    int transition = 0;
    for (;;) {
        unsigned op = next();
        if (op >= 1 && op <= MAX_PACKET && !transition) {
            u8 packet[MAX_PACKET];
            struct motion m;
            for (unsigned i = 0; i < op; ++i) packet[i] = next();
            if (!l->bytes && !boot_fields(l, op)) return 2;
            feed(&t, packet, op, &m);
            transition = t.stage >= PASSED;
            continue;
        }
        if (op == 128 && !transition && t.stage < TARGET)
            advance(&t);
        else if (op == 130 && !transition)
            refuse(&t, CHANGED);
        else if (op != 129 || !transition)
            return 2;
        if (!check(&t)) return 3;
        if (t.stage >= PASSED) break;
    }
    if (getchar() != EOF) return 2;
    printf("[");
    int indices[] = {t.axis[0], t.axis[1], t.button};
    for (unsigned i = 0; i < 3; ++i) {
        if (i) printf(",");
        int k = indices[i];
        if (k < 0)
            printf("null");
        else
            printf("[%u,%u,%d]", (unsigned)l->field[k].bit, (unsigned)l->field[k].width,
                   i < 2 ? t.sign[i] : 1);
    }
    puts("]");
    return 0;
}
