/* ACPI 6.5 §5.2. Read only complete, checksummed tables in ACPI memory.
 * AML literals are hints. Multiple mutually exclusive models can coexist. */
#include "pad.h"

struct pad_info info;
static u8 *map;
static u64 stride, count;
static u32 get(const u8 *p) { return word(p) | word(p+2) << 16; }
static u8 *address(const u8 *p) { return (u8 *)(get(p) | (u64)get(p+4) << 32); }
static u32 valid(const u8 *p, u32 n) {
    u64 a = (u64)p;
    if (!a || a > (1ULL << 47) - n) return 0;
    for (u64 i = 0; i < count; i++) {
        u64 *d = (u64 *)(map + i*stride);
        if (((u32)*d == 9 || (u32)*d == 10) && a >= d[1] && (a - d[1] + n) <= d[3] << 12) return 1;
    }
    return 0;
}
static u32 table(u8 *p, u32 n) {
    if (!valid(p,36)) return 0;
    if (!n) n = get(p+4);
    if (n < 36 || n > 2097152 || !valid(p,n)) return 0;
    u8 sum = 0;
    for (u32 i = 0; i < n; i++) sum += p[i];
    return sum ? 0 : n;
}

static void aml(u8 *p, u32 n) {
    info.tables++;
    for (u32 i = 36; i + 8 <= n; i++) {
        u32 name = get(p+i);
        if (name == 0x30445054) info.flags |= 1; /* TPD0 */
        if (name != 0x4e414c45 && name != 0x414e5953 && name != 0x56594c49) continue; /* ELAN SYNA ILYV */
        u32 j = 4;
        for (; j < 8; j++) {
            u8 c = p[i+j];
            if (!(c >= '0' && c <= '9') && !(c >= 'A' && c <= 'F')) break;
        }
        if (j != 8) continue;
        for (j = 0; j < 6; j++) {
            u8 *slot = info.names[j];
            if (!*slot) copy(slot,p+i,8);
            if (get(slot) == name && get(slot+4) == get(p+i+4)) break;
        }
    }
}

void inventory(void *entries, u64 size, u8 *mem, u64 step, u32 total) {
    map = mem;
    stride = step;
    count = total;
    for (u32 i = 0; i < 4; i++) info.bus[i] = pci(0x800 + (i << 8));
    u64 *entry = entries;
    for (u32 i = 0; entry && i < size && i < 1024; i++, entry += 3) {
        if (entry[0] != 0x11d3e4f18868e871ULL || entry[1] != 0x81883cc7800022bcULL) continue;
        u8 *r = (u8 *)entry[2];
        if (!table(r,36) || get(r) != 0x20445352 || get(r+4) != 0x20525450 || r[15] < 2) return;
        u8 *x = address(r+24);
        u32 len = table(x,0);
        if (!len || get(x) != 0x54445358) return;
        for (u32 at = 36; at+8 <= len && at < 8192; at += 8) {
            u8 *p = address(x+at);
            if (!valid(p,36)) continue;
            if (get(p) == 0x50434146) {
                u32 n = table(p,0);
                if (n < 44) continue;
                u8 *dsdt = n >= 148 ? address(p+140) : 0;
                p = dsdt ? dsdt : (u8 *)(u64)get(p+40);
                if (!valid(p,36) || get(p) != 0x54445344) continue;
            } else if (get(p) != 0x54445353) continue;
            u32 n = table(p,0);
            if (n) aml(p,n);
        }
        return;
    }
}
