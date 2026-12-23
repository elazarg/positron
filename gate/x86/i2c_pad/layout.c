/* HID short items. Accept a parallel touchpad report and a separate
 * byte-sized Input Mode feature. Never infer offsets from product IDs. */
#include "pad.h"

struct globals { unsigned page, id, size, count, low, high; };

static struct pad_field *field(struct pad_layout *l, unsigned finger, unsigned usage) {
    if (!finger) {
        if (usage == 0xd0054) return &l->count;
        if (usage == 0x90001) return &l->button;
        return 0;
    }
    struct pad_finger *f = &l->slot[finger - 1];
    switch (usage) {
    case 0xd0042: return &f->tip;
    case 0xd0047: return &f->confidence;
    case 0xd0051: return &f->id;
    case 0x10030: return &f->x;
    case 0x10031: return &f->y;
    default: return 0;
    }
}

int pad_describe(struct pad_layout *l, const u8 *bytes, unsigned n) {
    struct globals g = {0}, stack[8];
    unsigned depth = 0, app = 0, top = 0, finger = 0, used = 0, usages[32];
    unsigned bits = 8, finger_depth = 0, pads = 0;
    u8 inputs[256] = {0}, features[256] = {0};
    for (unsigned i = 0; i < sizeof(*l); ++i) ((u8 *)l)[i] = 0;
    if (!bytes || !n || n > PAD_DESC) return 0;
    for (unsigned i = 0; i < n;) {
        unsigned tag = bytes[i++], len = tag & 3, value = 0;
        if (len == 3) len = 4;
        if (len > n - i || tag == 0xfe) return 0;
        for (unsigned j = 0; j < len; ++j) value |= (unsigned)bytes[i++] << (8*j);
        tag &= ~3u;
        switch (tag) {
        case 0x04:
            if (value > 65535) return 0;
            g.page = value;
            break;
        case 0x14: g.low = value; break;
        case 0x24: g.high = value; break;
        case 0x74: g.size = value; break;
        case 0x94: g.count = value; break;
        case 0x84:
            if (!value || value > 255) return 0;
            g.id = value;
            break;
        case 0xa4:
            if (len || top == 8) return 0;
            stack[top++] = g;
            break;
        case 0xb4:
            if (len || !top) return 0;
            g = stack[--top];
            break;
        case 0x08:
            if (!len || used == 32) return 0;
            usages[used++] = len == 4 ? value : (g.page << 16) | value;
            break;
        case 0x18: case 0x28:
            if (app == 0xd0005 || app == 0xd000e) return 0;
            break;
        case 0xa0:
            if (!depth) {
                if (value != 1 || used != 1) return 0;
                app = usages[0];
                if (app == 0xd0005 && ++pads > 1) return 0;
            } else if (app == 0xd0005 && used == 1 && usages[0] == 0xd0022) {
                if (finger || l->fingers == PAD_CONTACTS) return 0;
                finger = ++l->fingers;
                finger_depth = depth + 1;
            }
            if (++depth > 16) return 0;
            break;
        case 0xc0:
            if (!depth || len) return 0;
            if (depth == finger_depth) finger = 0;
            if (!--depth) app = 0;
            break;
        case 0xb0:
            if (!depth || !g.id) return 0;
            if (app == 0xd000e && used == 1 && usages[0] == 0xd0052) {
                if (l->mode_id || features[g.id] || g.size != 8 || g.count != 1 ||
                    g.low || g.high < 3 || g.high > 255 || value != 2) return 0;
                l->mode_id = g.id;
            } else if (app == 0xd000e && used == 2 &&
                       usages[0] == 0xd0057 && usages[1] == 0xd0058) {
                if (l->switches || features[g.id] || g.size != 1 || g.count != 2 ||
                    g.low || g.high != 1 || value != 2) return 0;
                l->switches = g.id;
            } else if (g.id == l->switches) {
                if (features[g.id] != 1 || !(value & 1) || g.size != 1 || g.count != 6)
                    return 0;
                features[g.id] = 2;
                break;
            } else if (g.id == l->mode_id) return 0;
            features[g.id] = 1;
            break;
        case 0x80:
            if (!depth || !g.id || !g.size || !g.count) return 0;
            if (app != 0xd0005) {
                if (g.id == l->id) return 0;
                inputs[g.id] = 1;
                break;
            }
            if (inputs[g.id] || (l->id && g.id != l->id) ||
                g.count > ((PAD_MAX - 2) * 8 - bits) / g.size) return 0;
            l->id = g.id;
            if (!(value & 1)) {
                if (value != 2 || used != g.count) return 0;
                for (unsigned j = 0; j < used; ++j) {
                    struct pad_field *f = field(l, finger, usages[j]);
                    if (!f) continue;
                    if (f->width || g.size > 16 || g.low || !g.high ||
                        g.high >= (1u << g.size)) return 0;
                    *f = (struct pad_field){bits + j * g.size, g.size, g.high};
                }
            }
            bits += g.count * g.size;
            break;
        case 0x90: case 0x34: case 0x44: case 0x54: case 0x64: break;
        default: return 0;
        }
        if (!(tag & 12)) used = 0;
    }
    /* Some devices leave a saved global state at EOF. Only POP consumes it. */
    if ((l->switches && features[l->switches] != 2) || depth || used || !l->fingers || !l->id || !l->mode_id ||
        l->count.high < l->fingers || l->button.high != 1) return 0;
    l->bytes = (bits + 7) / 8;
    for (unsigned i = 0; i < l->fingers; ++i) {
        const struct pad_finger *f = l->slot + i;
        if (!f->id.width || f->tip.width != 1 || f->confidence.width != 1 || f->tip.high != 1 || f->confidence.high != 1 ||
            !f->x.width || !f->y.width || f->x.high != l->slot[0].x.high ||
            f->y.high != l->slot[0].y.high) return 0;
    }
    return 1;
}
