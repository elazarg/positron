/* A small subset of ACPI 6.4 section 6.4.3. Consume evaluated _CRS
 * bytes and the integer result of the HID _DSM revision 1 function 1.
 * No AML evaluator, signal access or hardware ownership lives here. */
#ifndef POSITRON_PAD_RESOURCES_H
#define POSITRON_PAD_RESOURCES_H
#include "../boot.h"

struct pad_wiring {
    const char *i2c, *gpio; /* resolved absolute ACPI resource sources */
    u32 speed, pin;        /* supported bus speed and active-low level input */
};
struct pad_assignment { u32 address, descriptor; };

static u32 pad_word(const u8 *p) { return p[0] | (u32)p[1] << 8; }

static int pad_path(const u8 *p, unsigned n, const char *name) {
    if (!name || n < 3 || p[0] != '\\' || p[n-1]) return 0;
    for (unsigned i = 0; i + 1 < n; ++i)
        if (!p[i] || p[i] != (u8)name[i]) return 0;
    return name[n-1] == 0;
}

static int pad_resources(struct pad_assignment *out, const struct pad_wiring *w,
                         const char *cid, const u8 *crs, unsigned n, u64 dsm) {
    *out = (struct pad_assignment){0};
    if (!w || !cid || !crs || n < 2 || n > 4096 || !dsm || dsm > 65535) return 0;
    for (unsigned i = 0; i < sizeof("PNP0C50"); ++i)
        if (cid[i] != "PNP0C50"[i]) return 0;
    if (crs[n-2] != 0x79) return 0;
    if (crs[n-1]) {
        u8 sum = 0;
        for (unsigned i = 0; i < n; ++i) sum += crs[i];
        if (sum) return 0;
    }
    unsigned address = 0, interrupt = 0;
    n -= 2;
    while (n) {
        if (n < 3) return 0;
        unsigned len = 3 + pad_word(crs+1);
        if (len > n) return 0;
        if (crs[0] == 0x8e) {
            /* I2cSerialBusV2, controller initiated, 7-bit, exclusive
             * consumer, source index 0, no vendor data. */
            if (address || len < 18 || crs[3] != 2 || crs[4] || crs[5] != 1 ||
                crs[6] != 2 || pad_word(crs+7) || crs[9] != 1 || pad_word(crs+10) != 6 ||
                !pad_path(crs+18, len-18, w->i2c)) return 0;
            u32 hz = pad_word(crs+12) | pad_word(crs+14) << 16;
            address = pad_word(crs+16);
            if (!hz || hz != w->speed || address < 8 || address > 0x77) return 0;
        } else if (crs[0] == 0x8c) {
            /* Exclusive GpioInt, level active low, optional wake. One
             * pin, default pull, no debounce or vendor extension. */
            if (interrupt || len < 25 || crs[3] != 1 || crs[4] || pad_word(crs+5) != 1 ||
                (pad_word(crs+7) & ~0x10u) != 2 || crs[9] || pad_word(crs+10) ||
                pad_word(crs+12) || pad_word(crs+14) != 23 || crs[16] ||
                pad_word(crs+17) != 25 || pad_word(crs+19) != len || pad_word(crs+21) ||
                pad_word(crs+23) != w->pin || !pad_path(crs+25, len-25, w->gpio)) return 0;
            interrupt = 1;
        } else return 0;
        crs += len;
        n -= len;
    }
    if (!address || !interrupt) return 0;
    *out = (struct pad_assignment){address, (u32)dsm};
    return 1;
}
#endif
