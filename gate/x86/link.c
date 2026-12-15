/* Local keyboard and virtual UART share a finite operator vocabulary. */
#include "platform.h"
extern const u8 forbidden[], spin[], successor[];
extern void key_init(void);
extern int key_poll(void);
extern void link_screen(const struct boot_info *, u32, u32, u32, u64, u32, u32, u32, int);

static const struct boot_info *screen;
static u32 session, next = 1, op, arg, state;
static u64 value;
static int uart, radio;

static u8 in(u16 port) {
    u8 data;
    __asm__ volatile("inb %1,%0" : "=a"(data) : "Nd"(port));
    return data;
}

static void out(u16 port, u8 data) {
    __asm__ volatile("outb %0,%1" :: "a"(data), "Nd"(port));
}

static void send(u8 ch) {
    for (u32 i = 0; i < 100000; ++i)
        if (in(0x3fd) & 32) {
            out(0x3f8, ch);
            return;
        }
}

static void hex(u64 n, int digits) {
    while (digits--)
        send("0123456789abcdef"[(n >> (digits*4)) & 15]);
}

static void report(void) {
    if (!uart) return;
    send('@');
    hex(session, 8);
    hex(next, 4);
    hex(op, 1);
    hex(state, 1);
    hex(value, 16);
    send('\n');
}

/* Check transcription and sequence. Physical presence or the relay
 * controls admission. These four digits are public. */
static int valid(u32 code) {
    u32 word = code / 10000;
    if (next > 9999 || word < 1000 || word > 6000 || (word >= 4000 && word % 1000))
        return 0;
    return code % 10000 == (session % 10000 + next*7919 + word*3571) % 10000;
}

static _Noreturn void execute(void) {
    if (op == 4) {
        install(forbidden, spin);
        enter_user(USER_CODE, USER_TOP, 2, root_page());
    }
    if (op == 5) {
        install(spin, successor);
        timer_start();
        enter_user(USER_CODE, USER_TOP, 0x202, 0);
    }
    /* mov rcx,rax then add/xor a bounded imm32 and return via int 80.
     * SET is ADD with a zero starting value. */
    const u8 program[] = {0x48,0x89,0xc8, 0x48,op == 3 ? 0x35 : 0x05,
                          arg & 255, arg >> 8, 0,0, 0xcd,0x80};
    install(program, program+sizeof(program));
    enter_user(USER_CODE, USER_TOP, 2, op == 1 ? 0 : value);
}

static _Noreturn void wait_for_operator(void) {
    for (;;) {
        link_screen(screen, session, next, op, value, state, 0, 0, radio);
        report();
        if (state == 4)
            for (;;) __asm__ volatile("cli; hlt");
        u32 entry = 0, digits = 0;
        int receiving = !uart;
        for (;;) {
            __asm__ volatile("pause");
            int c = uart ? (in(0x3fd) & 1 ? in(0x3f8) : -1) : key_poll();
            if (c < 0) continue;
            if (uart && (c == '?' || c == '!')) {
                entry = digits = 0;
                receiving = c == '!';
                if (!receiving) report();
                continue;
            }
            if (!receiving) continue;
            if (c == '\n') break;
            if (c == '\b' && digits && !uart) {
                --digits;
                entry /= 10;
            } else if (c >= '0' && c <= '9' && digits < 8) {
                ++digits;
                entry = entry*10 + c-'0';
            } else {
                digits = 0;
                break;
            }
            if (!uart) link_screen(screen, session, next, op, value, state, entry, digits, radio);
        }
        if (digits != 8 || !valid(entry)) {
            state = 5;
            continue;
        }
        op = entry / 10000000;
        arg = (entry / 10000) % 1000;
        if (op != 6) execute();
        ++next;
        state = 4;
    }
}

_Noreturn void link_result(const struct trap *trap, u64 result, u64 address) {
    if (op == 4 && trap->vector == 14 && trap->ip == USER_CODE &&
            address == root_page() && trap->error == 5) {
        state = 2;
    } else if (op == 5 && trap->vector == TIMER && (trap->flags & 512) &&
               result && trap->ip < USER_CODE + ((u64)successor - (u64)spin)) {
        timer_finish();
        state = 3;
    } else if (op >= 1 && op <= 3 && trap->vector == 128 &&
               result == (op == 1 ? arg : op == 2 ? value + arg : value ^ arg)) {
        value = result;
        state = 1;
    } else {
        failure(0x301);
    }
    if (++next > 9999) state = 4;
    wait_for_operator();
}

_Noreturn void link_start(const struct boot_info *boot, int serial, u64 initial) {
    u32 lo, hi;
    __asm__ volatile("rdtsc" : "=a"(lo), "=d"(hi));
    session = lo ^ hi;
    screen = boot;
    value = initial;
    radio = radio_probe();
    uart = serial;
    if (uart) {
        out(0x3fb, 0x80);
        out(0x3f8, 1);
        out(0x3f9, 0);
        out(0x3fb, 3);
        out(0x3f9, 0);
        out(0x3fa, 7);
        send('\n');
    } else {
        key_init();
    }
    wait_for_operator();
}
