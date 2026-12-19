/* Two RAM banks for compatible, owner-authenticated runtime releases.
 * The physical boot copy is always available. No disk or firmware writes. */
#include "pad.h"

extern u64 live_pages;
enum { BANK = 32768, HEADER = 312, LIMIT = BANK + HEADER };
static u8 stage[LIMIT];
static struct service services;
static runtime *active = positron, *previous;
static u64 trial_start, last_chunk;
static struct revision {
    u32 generation, trial, staged, enabled;
    u8 digest[32];
} live = {.generation = POS_VERSION}, prior;

static int equal(const u8 *a, const u8 *b) {
    u32 d = 0;
    for (u32 i = 0; i < 16; i++) d |= a[i]^b[i];
    return !d;
}
static u32 number(const u8 *p) { return word(p) | word(p+2)<<16; }

#include "verify.h"

/* A companion shares turns with the confirmed foreground. A normal trial
 * still replaces it temporarily and is never called during rollback. */
enum { COMPANION = 2 };
static runtime *foreground(void) { return live.trial == COMPANION ? previous : active; }
static void revert(void) {
    if (live.trial) {
        if (live.trial == COMPANION) active(&services,PAUSE,0,0,0);
        active = previous;
        live = prior;
    }
}
extern u32 removable(u8 *dst, u32 limit), media_status;
static int activate(u32 companion);
void trial_check(enum trial_result reason) {
    if (reason || (live.trial == 1 && ticks()-trial_start >= ms(20000))) revert();
    if (live.staged && (reason || ticks()-last_chunk > ms(15000))) live.staged = 0;
    if (reason || local_only) return;
    active(&services,TICK,0,0,0);
    if (live.trial == COMPANION) previous(&services,TICK,0,0,0);
    int accept = live.enabled && !live.trial && !live.staged;
    u32 n = removable(stage,accept ? LIMIT : 0);
    if (n) {
        live.staged = n;
        if (!activate(0)) {
            u8 output[BLOCK];
            if (active(&services,REPORT,14,output,BLOCK)==4 && number(output)==live.generation) {
                live.trial = 0;
                media_status = 12;
            } else revert();
        } else media_status = 11;
        live.staged = 0;
    }
}

/* Authentication covers format, generation, length, entry and digest. A
 * pairing secret alone cannot authorize a release. */
#ifdef CATALOG_SIZE
__attribute__((noinline,section(".startup")))
#endif
static int activate(u32 companion) {
    u8 digest[32];
    if (!live.enabled || live.trial || live.staged <= HEADER ||
        number(stage) != 0x4c534f50 || number(stage+4) != 0x31455649) return -1;
    u32 version = number(stage+8), size = number(stage+12), entry = number(stage+16);
    if (size != live.staged-HEADER || entry >= size || version <= live.generation || number(stage+20)) return -1;
    if (!verified_release(stage)) return -1;
    sha256(stage+HEADER,size,digest);
    if (!equal(stage+24,digest) || !equal(stage+40,digest+16)) return -1;
    u8 *dst = (u8 *)live_pages;
    if ((u64)active >= live_pages && (u64)active < live_pages+BANK) dst += BANK;
    copy(dst,stage+HEADER,size);
    for (u32 i = size; i < BANK; i++) dst[i] = 0;
    __asm__ volatile("mfence" ::: "memory");
    runtime *next = (runtime *)(dst+entry);
    /* The signed entry point must explicitly accept the requested mode. */
    int role = companion ? 0x53564331 : 0; /* SVC1 */
    if (next(&services,START,role,0,0) != role) return -1;
    previous = active;
    live.staged = 0;
    prior = live;
    trial_start = ticks();
    live.trial = 1 + companion;
    live.generation = version;
    copy(live.digest,digest,32);
    active = next;
    return 0;
}
#ifdef CATALOG_SIZE
#include "preload.h"
__attribute__((noinline,section(".startup")))
#endif
static int update(u32 offset, const u8 *p, u32 n) {
    if (!live.enabled) return -1;
#ifdef CATALOG_SIZE
    if (offset == 65531 && !n && live.generation == 13) return activate(1);
    if (offset == 65532) return stage_program(p,n);
#endif
    if (offset == 65535 && !n) return activate(0);
    if (offset == 65534 && live.trial == 1 && n == 32 &&
        equal(p,live.digest) && equal(p+16,live.digest+16)) {
        live.trial = 0;
        return 0;
    }
    if (offset == 65533 && !n) {
        revert();
        live.staged = 0;
        return 0;
    }
    if (live.trial || (offset && offset != live.staged) || !n || offset+n > LIMIT) return -1;
    copy(stage+offset,p,n);
    last_chunk = ticks();
    live.staged = offset+n;
    return 0;
}
