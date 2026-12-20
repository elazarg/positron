/* Local keyboard and virtual UART share a finite operator vocabulary. */
#include "link_fault.h"
extern const u8 forbidden[], spin[], successor[];
extern void key_init(void);
extern int key_poll(void);
extern void link_screen(const struct boot_info *, u32, u32, u32, u64, u32, const u8 *, u32, int);

static const struct boot_info *screen;
static u32 session, next = 1, op, arg, state;
static u64 value;
static struct program resident;
static u32 installed;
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
    if (resident.count) {
        send(':');
        for (u32 i = 0; i < resident.count; ++i) {
            send('0' + resident.tokens[i]/10);
            send('0' + resident.tokens[i]%10);
        }
    }
    send('\n');
}

/* Check transcription and sequence. Physical presence or the relay
 * controls admission. These four digits are public. */
static u32 number(const u8 *digits, u32 count) {
    u32 result = 0;
    for (u32 i = 0; i < count; ++i) result = result*10 + digits[i];
    return result;
}

static int accept(const u8 *data, u32 size) {
    if (size < 8 || next > 9999) return 0;
    u32 word = number(data, 4), command = word/1000, operand = word%1000;
    if (!command || command > 8 || (command >= 4 && command != 7 && operand) ||
        (command == 8 && !resident.count)) return 0;
    if (size != 8 + (command == 7 ? 2*operand : 0)) return 0;
    u32 check = (session % 10000 + next*7919 + word*3571) % 10000;
    for (u32 i = 4; i < size-4; ++i) check = (check*11 + data[i]) % 10000;
    if (check != number(data+size-4, 4)) return 0;
    if (command == 7 && !compile_program(&resident, data+4, operand)) return 0;
    op = command;
    arg = operand;
    return 1;
}

static _Noreturn void arithmetic(const u8 *code, u32 size, u64 input) {
    install(code, code + size);
    installed = size;
    enter_user(USER_CODE, USER_TOP, 2, input);
}

static _Noreturn void execute(void) {
    if (op == 8)
        arithmetic(resident.code, resident.size, value);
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
    arithmetic(program, sizeof(program), op == 1 ? 0 : value);
}

static _Noreturn void wait_for_operator(void) {
    installed = 0;
    for (;;) {
        link_screen(screen, session, next, op, value, state, 0, 0, radio);
        report();
        if (state == 4 || next > 9999)
            for (;;) __asm__ volatile("cli; hlt");
        u8 data[MAX_DIGITS];
        u32 digits = 0;
        int receiving = !uart, invalid = 0;
        for (;;) {
            __asm__ volatile("pause");
            int c = uart ? (in(0x3fd) & 1 ? in(0x3f8) : -1) : key_poll();
            if (c < 0) continue;
            if (uart && (c == '?' || c == '!')) {
                invalid = digits = 0;
                receiving = c == '!';
                if (!receiving) report();
                continue;
            }
            if (!receiving) continue;
            if (c == '\n') break;
            if (c == '\b' && !uart) {
                if (digits) --digits;
            } else if (c >= '0' && c <= '9' && digits < MAX_DIGITS) {
                data[digits++] = c-'0';
            } else {
                invalid = 1;
            }
            if (!uart) link_screen(screen, session, next, op, value, state, data, digits, radio);
        }
        if (invalid || !accept(data, digits)) {
            state = 5;
            continue;
        }
        if (op != 6 && op != 7) execute();
        state = ++next > 9999 || op == 6 ? 4 : 6;
    }
}

_Noreturn void link_error(const struct trap *trap) {
    state = user_error(trap, op, installed);
    if (!state) failure(0x203);
    ++next;
    wait_for_operator();
}

_Noreturn void link_result(const struct trap *trap, u64 result, u64 address) {
    if (op == 4 && trap->vector == 14 && trap->ip == USER_CODE &&
            address == root_page() && trap->error == 5) {
        state = 2;
    } else if (op == 5 && trap->vector == TIMER && (trap->flags & 512) &&
               result && trap->ip < USER_CODE + ((u64)successor - (u64)spin)) {
        timer_finish();
        state = 3;
    } else if (op == 8 && trap->vector == 128 && trap->ip == USER_CODE + resident.size) {
        value = result;
        state = 1;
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
