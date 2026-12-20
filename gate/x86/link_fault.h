#ifndef POSITRON_X86_LINK_FAULT_H
#define POSITRON_X86_LINK_FAULT_H
#include "platform.h"
#include "program.h"

enum { LINK_DIVIDE = 7, LINK_INVALID = 8, LINK_STATES };

/* Only the arithmetic calls have no armed timer, no other pending work
 * and no visible effect until INT 80 returns. RUN may have pushed operands
 * at the point it stopped. No part of the dropped user stack is consumed. */
static inline u32 user_error(const struct trap *t, u32 op, u32 installed) {
    if (op != 8 && (op < 1 || op > 3)) return 0;
    u64 stack = op == 8 ? 8 * MAX_TOKENS : 0;
    if (!installed || installed > PAGE || t->error || t->cs != 0x1b || t->ss != 0x23 ||
        t->ip < USER_CODE || t->ip >= USER_CODE + installed ||
        t->sp < USER_TOP - stack || t->sp > USER_TOP || (t->sp & 7))
        return 0;
    /* Arithmetic flags, the fixed bit and fault-time RF are the only
     * flags possible in these calls. In particular IF must be clear. */
    if (!(t->flags & 2) || (t->flags & ~0x108d7ULL)) return 0;
    return t->vector == 0 ? LINK_DIVIDE : t->vector == 6 ? LINK_INVALID : 0;
}
#endif
