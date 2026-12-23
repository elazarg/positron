/* One HID mouse application, one input report, Button 1 and two absolute
 * axes. Other fields occupy bits but never supply coordinates. */
#ifndef POSITRON_HID_H
#define POSITRON_HID_H

struct hid_field {
    unsigned offset, width;
    int low, high;
};

struct hid_pointer {
    unsigned id, bytes;
    struct hid_field button, x, y;
};

static int hid_signed(unsigned value, unsigned bytes) {
    if (bytes == 1) return (signed char)value;
    if (bytes == 2) return (short)value;
    return (int)value;
}

static int hid_layout(struct hid_pointer *out, const u8 *p, unsigned size, unsigned packet) {
    struct hid_pointer h = {0};
    unsigned page = 0, width = 0, count = 0, depth = 0, bits = 0, app = 0;
    unsigned usages[32], used = 0, first = 0, range = 0;
    int low = 0, high = 0;
    if (!packet || packet > 64) return 0;
    for (unsigned i = 0; i < size;) {
        unsigned tag = p[i++], n = tag & 3, v = 0;
        if (n == 3) n = 4;
        if (n > size - i || tag == 0xfe) return 0;
        for (unsigned j = 0; j < n; ++j) v |= (unsigned)p[i++] << (8 * j);
        tag &= ~3u;
        if (!n && tag != 0xc0) return 0;
        switch (tag) {
        case 0x04:
            if (v > 65535) return 0;
            page = v;
            break;
        case 0x14: low = hid_signed(v, n); break;
        case 0x24: high = low < 0 ? hid_signed(v, n) : (int)v; break;
        case 0x74: width = v; break;
        case 0x84:
            if (bits || h.id || !v || v > 255) return 0;
            h.id = v;
            break;
        case 0x94: count = v; break;
        case 0x08:
        case 0x18:
        case 0x28:
            if (n != 4) v |= page << 16;
            if (tag == 0x18) {
                if (range) return 0;
                first = v;
                range = 1;
            } else if (tag == 0x28) {
                if (!range || v < first || v - first >= 32 - used) return 0;
                for (unsigned j = 0; j <= v - first; ++j) usages[used++] = first + j;
                range = 0;
            } else {
                if (range || used == 32) return 0;
                usages[used++] = v;
            }
            break;
        case 0xa0:
            if (!depth) {
                if (app || v != 1 || used != 1 || usages[0] != 0x10002) return 0;
                app = 1;
            }
            if (++depth > 8) return 0;
            break;
        case 0xc0:
            if (!depth || n) return 0;
            --depth;
            break;
        case 0x80:
            if (!depth || !width || !count || count > (packet * 8 - bits) / width) return 0;
            if (!(v & 1)) {
                if (!(v & 2) || count != used) return 0;
                for (unsigned j = 0; j < count; ++j) {
                    struct hid_field *field = usages[j] == 0x10030 ? &h.x :
                                              usages[j] == 0x10031 ? &h.y :
                                              usages[j] == 0x90001 ? &h.button : 0;
                    if (!field) continue;
                    if ((v & (4 | 0x100)) || field->width || width > 16 || low >= high) return 0;
                    int limit = 1 << (width - (low < 0));
                    if (low < -limit || high >= limit) return 0;
                    if (field == &h.button && (low || high != 1)) return 0;
                    *field = (struct hid_field){bits + j * width, width, low, high};
                }
            }
            bits += count * width;
            break;
        case 0x90: case 0xb0: break;
        case 0x34: case 0x44: case 0x54: case 0x64: break;
        default: return 0;
        }
        if (!(tag & 12)) {
            if (range) return 0;
            used = 0;
        }
    }
    h.bytes = (bits + 7) / 8 + !!h.id;
    if (depth || used || range || !h.x.width || !h.y.width || !h.button.width || h.bytes > packet)
        return 0;
    *out = h;
    return 1;
}

static int hid_value(const u8 *p, struct hid_field f) {
    unsigned value = 0;
    for (unsigned j = 0; j < f.width; ++j) {
        unsigned bit = f.offset + j;
        value |= (unsigned)((p[bit / 8] >> (bit % 8)) & 1) << j;
    }
    int v = (int)value;
    if (f.low < 0 && (v & (1 << (f.width - 1)))) v -= 1 << f.width;
    if (v < f.low || v > f.high) return -1;
    return (int)((unsigned)(v - f.low) * 65535 / (unsigned)(f.high - f.low));
}

static int hid_sample(const struct hid_pointer *h, const u8 *p, u64 n, struct relative *r) {
    if (n != h->bytes || (h->id && *p++ != h->id)) return 0;
    int button = hid_value(p, h->button);
    r->x = hid_value(p, h->x);
    r->y = hid_value(p, h->y);
    r->left = button > 0;
    return button >= 0 && r->x >= 0 && r->y >= 0;
}
#endif
