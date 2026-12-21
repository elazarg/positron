/* USB HID 1.11 short items. Use only the top-level usage to decide
 * whether this is a touchpad. Do not consult individual field usages. */
#include "trial.h"

int boot_fields(struct layout *l, unsigned bytes) {
    /* Boot mice give us a fixed byte stream. Do not assume the positions
     * of X, Y, the wheel or the button in the candidate set. */
    if (bytes < 3 || bytes > 8) return 0;
    l->bytes = bytes;
    l->id = l->count = 0;
    for (unsigned i = 0; i < bytes; ++i) l->field[l->count++] = (struct field){8 * i, 8, 1, 1};
    for (unsigned i = 0; i < 8 * bytes; ++i) l->field[l->count++] = (struct field){i, 1, 0, 0};
    return 1;
}

struct globals {
    unsigned page, width, count, id, negative;
};

int touch_fields(struct layout *l, const u8 *p, unsigned n) {
    struct globals g = {0}, stack[8];
    unsigned depth = 0, top = 0, bits = 0, pad = 0, usage = 0, numbered = 0, pads = 0;
    u8 other[256];
    for (unsigned i = 0; i < 256; ++i) other[i] = 0;
    l->count = l->id = l->bytes = 0;
    for (unsigned i = 0; i < n;) {
        unsigned tag = p[i++], len = tag & 3, v = 0;
        if (len == 3) len = 4;
        if (len > n - i || tag == 0xfe) return 0;
        for (unsigned j = 0; j < len; ++j) v |= (u32)p[i++] << (8 * j);
        tag &= ~3u;
        switch (tag) {
        case 0x04:
            if (v > 65535) return 0;
            g.page = v;
            break;
        case 0x14:
            if (!len) return 0;
            g.negative = v >> (8 * len - 1);
            break;
        case 0x74: g.width = v; break;
        case 0x84:
            if (!v || v > 255 || other[0] || (bits && !l->id)) return 0;
            numbered = 1;
            g.id = v;
            break;
        case 0x94: g.count = v; break;
        case 0xa4:
            if (top == 8) return 0;
            stack[top++] = g;
            break;
        case 0xb4:
            if (!top) return 0;
            g = stack[--top];
            break;
        case 0x08:
            if (!depth && !usage) usage = len == 4 ? v : (g.page << 16) | v;
            break;
        case 0xa0:
            if (!depth) {
                pad = v == 1 && usage == 0x000d0005;
                if (pad && ++pads != 1) return 0;
            }
            if (++depth > 32) return 0;
            break;
        case 0xc0:
            if (!depth) return 0;
            if (!--depth) pad = 0;
            break;
        case 0x80:
            if (!depth || !len || (numbered && !g.id)) return 0;
            if (!pad) {
                if (bits && l->id == g.id) return 0;
                other[g.id] = 1;
                break;
            }
            if (other[g.id] || (bits && l->id != g.id)) return 0;
            l->id = g.id;
            if (!g.width || !g.count || g.count > (8 * (MAX_PACKET - numbered) - bits) / g.width)
                return 0;
            for (unsigned j = 0; j < g.count; ++j, bits += g.width) {
                if ((v & 3) != 2 || (v & 0x100) || g.width > 16) continue;
                if (l->count == MAX_FIELDS) return 0;
                l->field[l->count++] =
                    (struct field){bits, g.width, !!(v & 4), g.width > 1 && g.negative};
            }
            break;
        case 0x90:
        case 0xb0: break;
        default:
            /* Skip defined range, unit, usage and string metadata only. */
            if (tag == 0x24 || tag == 0x34 || tag == 0x44 || tag == 0x54 || tag == 0x64) break;
            if ((tag & 12) != 8 || tag >= 0xa8 || tag == 0x68) return 0;
        }
        if (!(tag & 12)) usage = 0;
    }
    if (top || depth || l->count < 3) return 0;
    l->bytes = (bits + 7) / 8;
    return 1;
}
