/* Poll the first i8042 port after firmware handoff. The numeric operator and
 * the BLE program console share the controller and prefix handling. */
#include "boot.h"

enum { DATA = 0x60, CONTROL = 0x64, FULL = 1, BUSY = 2, AUX = 32, ERROR = 192 };
static u8 online, translated, extended, release, skip;
#ifdef BLE_BOOT
static u64 down;
static int caps, modifiers;
#else
static u32 down;
#endif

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
#ifdef BLE_BOOT
    caps = modifiers = 0;
#endif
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

#ifdef BLE_BOOT
/* US main block. Index by translated scan number, with the corresponding
 * raw set 2 code at the same index. Keep F2 out of the program alphabet. */
static int typing(u8 code, int up) {
    static const u8 raw[] = {
        0,0x76,0x16,0x1e,0x26,0x25,0x2e,0x36,0x3d,0x3e,0x46,0x45,0x4e,0x55,0x66,0x0d,
        0x15,0x1d,0x24,0x2d,0x2c,0x35,0x3c,0x43,0x44,0x4d,0x54,0x5b,0x5a,0x14,
        0x1c,0x1b,0x23,0x2b,0x34,0x33,0x3b,0x42,0x4b,0x4c,0x52,0x0e,0x12,0x5d,
        0x1a,0x22,0x21,0x2a,0x32,0x31,0x3a,0x41,0x49,0x4a,0x59,0x7c,0x11,0x29,
        0x58,0x05,0x06,0x04,0x0c,0x03,
    };
    static const char plain[] = "\000\0331234567890-=\b\tqwertyuiop[]\n\000asdfghjkl;'`\000\\zxcvbnm,./\000*\000 ";
    static const char shifted[] = "\000\033!@#$%^&*()_+\b\tQWERTYUIOP{}\n\000ASDFGHJKL:\"~\000|ZXCVBNM<>?\000*\000 ";
    _Static_assert(sizeof(plain) == sizeof(shifted), "mismatched keyboard maps");
    if (!translated) {
        unsigned i = 1;
        while (i < sizeof(raw) && raw[i] != code) ++i;
        code = i;
    }
    if (!code || code >= sizeof(raw)) return -1;
    u64 bit = 1ULL << code;
    if (up) {
        down &= ~bit;
        return -1;
    }
    if (down & bit) return -1;
    down |= bit;
    if (code >= 60 && code <= 63) return 256 + code - 60; /* F2 to F5 */
    if (code == 58) caps ^= 1;
    if (code >= sizeof(plain) - 1 || !plain[code]) return -1;
    int shift = !!(down & ((1ULL << 42) | (1ULL << 54)));
    if (caps && plain[code] >= 'a' && plain[code] <= 'z') shift ^= 1;
    return shift ? shifted[code] : plain[code];
}
#endif

static int decode(u8 code) {
#ifndef BLE_BOOT
    static const u8 set2[] = {0x45,0x16,0x1e,0x26,0x25,0x2e,0x36,0x3d,0x3e,0x46,0x66,0x5a};
    static const u8 set1[] = {0x0b,0x02,0x03,0x04,0x05,0x06,0x07,0x08,0x09,0x0a,0x0e,0x1c};
#endif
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
#ifdef BLE_BOOT
            /* Right Ctrl/Alt and the dedicated Delete key have an E0 prefix.
             * Left Ctrl (29) and Alt (56) already live in the main key map. */
            int bit = code == (translated ? 0x1d : 0x14) ? 1 :
                      code == (translated ? 0x38 : 0x11) ? 2 :
                      code == (translated ? 0x53 : 0x71) ? 4 : 0;
            int pressed = !keyup && !(modifiers & bit);
            modifiers = keyup ? modifiers & ~bit : modifiers | bit;
            if (pressed && bit == 4 && ((modifiers & 1) || (down & (1ULL << 29))) &&
                ((modifiers & 2) || (down & (1ULL << 56)))) return 260;
#endif
            return -1;
        }
#ifdef BLE_BOOT
        return typing(code, keyup);
#else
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
#endif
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
