/* Exercise the receiver's real exchange() with two counting runtimes.
 * An invocation changes the report, even when the caller sees an error. */
#define POS_VERSION 1
#define BLE_SOURCE_ID "test-receiver-01"
#include "touch/session.c"

struct pad_info info;
u32 media_status, local_only;
u64 live_pages, ticks_per_ms;
u8 modulus[257];

_Noreturn void stop(u32 code) { (void)code; __builtin_trap(); }
u32 pci(u32 index) { (void)index; return 0; }
void plot(u32 point, u32 color) { (void)point; (void)color; }
void console_byte(u8 byte) { (void)byte; }
u32 removable(u8 *out, u32 limit) { (void)out; (void)limit; return 0; }

static u32 calls;
u32 reports(void) { return calls; }
void end_of_sequence(void) { sequence = ~0u - 1; }

int positron(struct service *svc, u32 op, u32 page, u8 *dst, u32 length) {
    (void)svc;
    if (op == START) calls = 0;
    if (op != REPORT) return 0;
    calls++;
    if (page == 3) return -1;
    if (page == 4) return length + 1;
    if (page == 5) return 0;
    for (u32 i = 0; i < length; i++) dst[i] = calls;
    return length;
}

static int companion(struct service *svc, u32 op, u32 page, u8 *dst, u32 length) {
    if (op != REPORT) return 0;
    return positron(svc, op, page, dst, length) == BLOCK ? 1 : -1;
}

void join(void) {
    prior = live;
    previous = active;
    live.trial = COMPANION;
    active = companion;
}
