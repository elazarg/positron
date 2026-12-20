/* Finite acceptance sequence for the x86 port. Only bundled probes run. */
#include "platform.h"

extern const u8 answer[], forbidden[], spin[], successor[], challenge[], programs_end[];
static const struct boot_info *system;
static unsigned phase;
static int witness;
static u64 nonce;

#ifdef OPERATOR_LINK
_Noreturn void link_start(const struct boot_info *, int, u64);
_Noreturn void link_error(const struct trap *);
_Noreturn void link_result(const struct trap *, u64, u64);
#endif

static inline u8 input(u16 port) {
    u8 data;
    __asm__ volatile("inb %1,%0" : "=a"(data) : "Nd"(port));
    return data;
}

static inline void output(u16 port, u8 data) {
    __asm__ volatile("outb %0,%1" :: "a"(data), "Nd"(port));
}

static void log_text(const char *s) {
    if (witness)
        while (*s)
            output(0xe9, *s++);
}

static void log_hex(u64 value) {
    if (witness) {
        output(0xe9, ' ');
        for (int i = 60; i >= 0; i -= 4)
            output(0xe9, "0123456789abcdef"[(value >> i) & 15]);
    }
}

static void event(const char *name, u64 value) {
    log_text(name);
    log_hex(value);
    log_text("\n");
}

static _Noreturn void halt(void) {
    for (;;)
        __asm__ volatile("cli; hlt");
}

_Noreturn void failure(u64 detail) {
    event("FAIL", detail);
    display(system, 0, detail);
    halt();
}

/* Only the QEMU test rig advertises both a hypervisor and an E9 witness.
 * A physical boot neither touches COM1 nor waits for an external host. */
static u64 receive(void) {
    u64 value = 0;
    for (unsigned i = 0; i < 8; ++i) {
        unsigned tries = 8000000;
        while (!(input(0x3fd) & 1)) {
            if (!--tries)
                failure(0x201);
            __asm__ volatile("pause");
        }
        value |= (u64)input(0x3f8) << (8*i);
    }
    return value;
}

_Noreturn void gate_main(const struct boot_info *boot) {
    system = boot;
    u32 cpu[4];
    cpuid(1, cpu);
    witness = (cpu[2] >> 31) && input(0xe9) == 0xe9;
    log_text("POSITRON X64 1\nEXIT");
    log_hex(boot->descriptors);
    log_hex(boot->conventional_pages);
    log_text("\n");
    display(boot, 1, boot->descriptors);
    activate(boot);
}

_Noreturn void active(void) {
    u64 current;
    __asm__ volatile("mov %%cr3, %0" : "=r"(current));
    if (current != root_page())
        failure(0x202);
    event("GATE", current);
    display(system, 2, current);
    phase = 1;
    install(answer, forbidden);
    enter_user(USER_CODE, USER_TOP, 2, 0);
}

static _Noreturn void pass(u64 value) {
    display(system, 6, value);
    log_text("HALT PASS\n");
    halt();
}

_Noreturn void caught(const struct trap *trap, u64 result, u64 address) {
#ifdef OPERATOR_LINK
    if (phase == 5 && (trap->vector == 0 || trap->vector == 6))
        link_error(trap);
#endif
    if (trap->cs != 0x1b || trap->ss != 0x23 || trap->sp != USER_TOP ||
        trap->ip < USER_CODE || trap->ip >= USER_CODE+PAGE)
        failure(0x203);
#ifdef OPERATOR_LINK
    if (phase == 5)
        link_result(trap, result, address);
#endif
    switch (phase++) {
    case 1:
        if (trap->vector != 128 || result != 42)
            failure(0x211);
        event("USER", result);
        display(system, 3, result);
        install(forbidden, spin);
        enter_user(USER_CODE, USER_TOP, 2, root_page());
    case 2:
        if (trap->vector != 14 || trap->error != 5 || address != root_page() ||
            trap->ip != USER_CODE)
            failure(0x212);
        log_text("FAULT");
        log_hex(trap->error);
        log_hex(address);
        log_text("\n");
        display(system, 4, address);
        install(spin, successor);
        timer_start();
        enter_user(USER_CODE, USER_TOP, 0x202, 0);
    case 3:
        if (trap->vector != TIMER || !result || !(trap->flags & 512) ||
            trap->ip >= USER_CODE + ((u64)successor - (u64)spin))
            failure(0x213);
        timer_finish();
        event("TIMER", trap->cs);
        display(system, 5, result);
        install(successor, challenge);
        enter_user(USER_CODE, USER_TOP, 2, 0);
    case 4:
        if (trap->vector != 128 || result != 43)
            failure(0x214);
#ifdef OPERATOR_LINK
        display(system, 6, result);
        link_start(system, witness, result);
#endif
        if (!witness)
            pass(result);
        output(0x3fb, 3); /* 8N1 */
        output(0x3f9, 0); /* polled */
        output(0x3fa, 7); /* enable and clear FIFO before inviting input */
        event("RESUME", result);
        nonce = receive();
        install(challenge, programs_end);
        enter_user(USER_CODE, USER_TOP, 2, nonce);
    case 5:
        if (trap->vector != 128 || !nonce || result != nonce)
            failure(0x215);
        event("CONTROL", result);
        pass(result);
    default:
        failure(0x216);
    }
}
