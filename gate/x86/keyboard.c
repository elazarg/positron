/* Poll the first i8042 port after firmware handoff. Only the number row,
 * Backspace and Enter belong to the operator input alphabet. */
#include "boot.h"

enum { DATA = 0x60, CONTROL = 0x64, FULL = 1, BUSY = 2, AUX = 32, ERROR = 192 };
static u8 online, translated, extended, release, skip;
static u32 down;

static u8 read_port(u16 port) {
    u8 value;
    __asm__ volatile("inb %1,%0" : "=a"(value) : "Nd"(port));
    return value;
}

static int send_byte(u16 port, u8 byte) {
    for (unsigned i = 0; i < 10000; ++i) {
        if (!(read_port(CONTROL) & BUSY)) {
            __asm__ volatile("outb %0,%1" :: "a"(byte), "Nd"(port));
            return 1;
        }
        __asm__ volatile("pause");
    }
    return 0;
}

void key_init(void) {
    online = extended = release = skip = 0;
    down = 0;
    if (read_port(CONTROL) == 0xff || !send_byte(CONTROL, 0xad))
        return;
    /* Inhibit keyboard traffic while sampling the translation bit.
     * Leave auxiliary port, scan set and controller configuration alone. */
    translated = 1;
    for (unsigned i = 0; i < 32 && (read_port(CONTROL) & FULL); ++i)
        read_port(DATA);
    if (send_byte(CONTROL, 0x20)) {
        for (unsigned i = 0; i < 10000; ++i) {
            u8 status = read_port(CONTROL);
            if (status & FULL) {
                u8 config = read_port(DATA);
                if (!(status & (AUX | ERROR))) {
                    translated = (config & 0x40) != 0;
                    break;
                }
            }
            __asm__ volatile("pause");
        }
    }
    online = send_byte(CONTROL, 0xae);
    if (online)
        send_byte(DATA, 0xf4); /* Enable scanning. ACK has no key mapping. */
}

static int decode(u8 code) {
    static const u8 set2[] = {0x45,0x16,0x1e,0x26,0x25,0x2e,0x36,0x3d,0x3e,0x46,0x66,0x5a};
    static const u8 set1[] = {0x0b,0x02,0x03,0x04,0x05,0x06,0x07,0x08,0x09,0x0a,0x0e,0x1c};
    if (skip) {
        --skip;
    } else if (code == 0xe1) {
        skip = translated ? 5 : 7; /* Pause */
        extended = release = 0;
    } else if (code == 0xe0) {
        extended = 1;
    } else if (!translated && code == 0xf0) {
        release = 1;
    } else {
        int keyup = translated ? code & 0x80 : release;
        if (translated)
            code &= 0x7f;
        release = 0;
        if (extended) {
            extended = 0;
            return -1;
        }
        for (unsigned i = 0; i < sizeof(set1); ++i) {
            if (code != (translated ? set1[i] : set2[i]))
                continue;
            u32 bit = 1u << i;
            if (keyup)
                down &= ~bit;
            else if (!(down & bit)) {
                down |= bit;
                return "0123456789\b\n"[i];
            }
            break;
        }
    }
    return -1;
}

int key_poll(void) {
    if (!online)
        return -1;
    u8 status = read_port(CONTROL);
    if (!(status & FULL) || status == 0xff)
        return -1;
    u8 code = read_port(DATA);
    if (status & AUX)
        return -1;
    if (status & ERROR) {
        extended = release = skip = 0;
        down = 0;
        return -1;
    }
    return decode(code);
}
