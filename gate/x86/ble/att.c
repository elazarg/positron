/* One unencrypted BLE link, one custom read/write characteristic. Use the
 * mandatory 23-byte ATT MTU even when the client offers more. The message
 * authenticator is independent of link pairing, handles and peer addresses. */
#include "seed.h"
#define UUID(n)                                                                                    \
    n, 0x62, 0x12, 0x84, 0x43, 0xdf, 0x5a, 0xb2, 0x23, 0x43, 0x3a, 0xa0, 0x71, 0x09, 0x52, 0x50
const u8 advert[32] = {31, 2, 1, 6, 17, 7, UUID(1), 9, 9, 'P', 'O', 'S', 'I', 'T', 'R', 'O', 'N'};
static const struct attribute {
    u16 type;
    u8 size, value[19];
} db[] = {{0, 0, {0}},
          {0x2800, 2, {0, 0x18}},
          {0x2803, 5, {2, 3, 0, 0, 0x2a}},
          {0x2a00, 8, {'P', 'O', 'S', 'I', 'T', 'R', 'O', 'N'}},
          {0x2803, 5, {2, 5, 0, 1, 0x2a}},
          {0x2a01, 2, {0, 0}},
          {0x2800, 2, {1, 0x18}},
          {0x2800, 16, {UUID(1)}},
          {0x2803, 19, {14, 9, 0, UUID(2)}},
          {0, 0, {UUID(2)}}};
#define LAST 9
static u8 request[REQUEST], reply[RESPONSE];
static u32 used, length, part;

void att_reset(void) {
    used = length = part = 0;
}

static u32 fragment(const u8 *p, u32 n) {
    if (local_only || n < 2) return 0;
    u32 index = p[0] & 127;
    if (!index) att_reset();
    if (index != part || used + n - 1 > REQUEST) {
        att_reset();
        return 0;
    }
    copy(request + used, p + 1, n - 1);
    used += n - 1;
    part++;
    if (p[0] & 128) {
        length = exchange(request, used, reply);
        used = part = 0;
        if (length && !reply[4]) authenticated(word(reply) | word(reply + 2) << 16);
    }
    return 1;
}

static u32 end_group(u32 h) {
    return h == 1 ? 5 : h == 6 ? 6 : LAST;
}

u32 att(const u8 *p, u32 n, u8 *out) {
    if (!n || n > 23) return 0;
    u32 h = n >= 3 ? word(p + 1) : 0, end = n >= 5 ? word(p + 3) : 0;
    /* Commands may queue prefixes. Only an acknowledged write can finish. */
    if (p[0] == 0x52 && h == LAST && n >= 5 && !(p[3] & 128)) fragment(p + 3, n - 3);
    if (p[0] & 0x40) return 0;
    u32 error = 6;
    out[0] = p[0] + 1;
    if (p[0] == 2 && n == 3) {
        put(out + 1, 23);
        return 3;
    }
    int find = p[0] == 0x10 || p[0] == 8 || p[0] == 4 || p[0] == 6;
    if (!h || (find && h > end))
        error = 1;
    else if (h > LAST)
        error = find ? 10 : 1;
    else if (p[0] == 0x12) {
        if (h == LAST && fragment(p + 3, n - 3)) return 1;
        error = 3;
    } else if ((p[0] == 0x0a && n == 3) || (p[0] == 0x0c && n == 5)) {
        u32 size = h == LAST ? length : db[h].size;
        const u8 *data = h == LAST ? reply : db[h].value;
        if (end <= size) {
            u32 count = size - end > 22 ? 22 : size - end;
            copy(out + 1, data + end, count);
            return count + 1;
        }
        error = 7;
    } else if (find && n >= 5) {
        error = 10;
        for (u32 i = h; i <= end && i <= LAST; i++) {
            const struct attribute *a = &db[i];
            if (p[0] == 4) {
                out[1] = i == LAST ? 2 : 1;
                put(out + 2, i);
                if (i == LAST) {
                    copy(out + 4, a->value, 16);
                    return 20;
                }
                put(out + 4, a->type);
                return 6;
            }
            if (n < 7 || a->type != word(p + 5)) continue;
            if (p[0] == 6 && a->type == 0x2800 && n == 7u + a->size) {
                u32 j = 0;
                while (j < a->size && p[7 + j] == a->value[j]) j++;
                if (j < a->size) continue;
                put(out + 1, i);
                put(out + 3, end_group(i));
                return 5;
            }
            if (n != 7 || (p[0] != 8 && !(p[0] == 16 && a->type == 0x2800))) continue;
            u32 prefix = p[0] == 16 ? 6 : 4;
            out[1] = prefix - 2 + a->size;
            put(out + 2, i);
            if (prefix == 6) put(out + 4, end_group(i));
            copy(out + prefix, a->value, a->size);
            return prefix + a->size;
        }
    }
    out[0] = 1;
    out[1] = p[0];
    put(out + 2, h);
    out[4] = error;
    return 5;
}
