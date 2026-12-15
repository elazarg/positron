#ifndef POSITRON_X86_PLATFORM_H
#define POSITRON_X86_PLATFORM_H
#include "boot.h"

#define PAGE 4096
#define USER_CODE  0x400000000000ULL
#define USER_TOP   (USER_CODE + 3*PAGE)
#define TIMER 238
#define NX (1ULL << 63)

struct trap {
    u64 vector, error, ip, cs, flags, sp, ss;
};

void display(const struct boot_info *, u32 stage, u64 detail);
_Noreturn void failure(u64 detail);
_Noreturn void activate(const struct boot_info *boot);
_Noreturn void enter_user(u64 code, u64 stack, u64 flags, u64 argument);
void timer_start(void);
void timer_finish(void);
u64 root_page(void);
void install(const u8 *begin, const u8 *end);

static inline void cpuid(u32 leaf, u32 out[4]) {
    __asm__ volatile("cpuid" : "=a"(out[0]), "=b"(out[1]), "=c"(out[2]), "=d"(out[3])
                     : "a"(leaf), "c"(0));
}
#endif
