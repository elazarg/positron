/* One machine, resumed by a command or an awaited keystroke. Nothing supplied by a peer becomes an x86 pointer. */
#include "seed.h"

enum { EMPTY, READY, YIELDED, HALTED, FAULT, WAITING };
enum { SYNC, BEGIN, APPEND, INSTALL, WRITE, READ, RUN, RESTART };
static u8 ram[65536], code[4096], staging[4096], key[16], receipt[16], cache[RESPONSE];
static u32 r[16], pc, state, size, staged, sequence, cached;

#ifndef BLE_SOURCE_ID
#define BLE_SOURCE_ID "0000000000000000"
#endif
struct diagnostics health = {.version = 1};

int waiting(void) {
    return state == WAITING;
}

void local_pause(void) {
    if (waiting()) {
        pc--;
        state = YIELDED;
    }
}

void seed_init(const u8 *secret) {
    local_pause();
    copy(health.source, (const u8 *)BLE_SOURCE_ID, sizeof(health.source));
    copy(key, secret, 16);
    cached = staged = 0;
    for (u32 i = 0; i < 16; i++) receipt[i] = 0;
    sequence = 1;
}

static int same(const u8 *a, const u8 *b, u32 n) {
    u32 diff = 0;
    for (u32 i = 0; i < n; i++) diff |= a[i] ^ b[i];
    return !diff;
}

static void reset(void) {
    for (u32 i = 0; i < 16; i++) r[i] = 0;
    pc = 0;
    state = READY;
}

static void run(void) {
    state = YIELDED;
    for (u32 i = 0; i < 65536; i++) {
        if (pc >= size / 4) {
            state = FAULT;
            health.faults++;
            health.fault_pc = pc;
            break;
        }
        const u8 *p = code + 4 * pc++;
        u32 *a = &r[p[1] >> 4], b = r[p[1] & 15], x = word(p + 2);
        switch (p[0]) {
        case 0:
            state = HALTED;
            return;
        case 1:
            *a = x;
            break;
        case 2:
            *a = b + x;
            break;
        case 3:
            *a += b;
            break;
        case 4:
            *a -= b;
            break;
        case 5:
            *a *= b;
            break;
        case 6:
            *a ^= b;
            break;
        case 7:
            *a = ram[(b + x) & 65535];
            break;
        case 8:
            ram[(b + x) & 65535] = *a;
            break;
        case 9:
            if (*a) pc = x;
            break;
        case 10:
            if (!*a) pc = x;
            break;
        case 11:
            *a = *a < b;
            break;
        case 12:
            *a <<= x & 31;
            break;
        case 13:
            *a >>= x & 31;
            break;
        case 14:
            plot(b, *a);
            break;
        case 15:
            return;
        case 16:
            *a = radio_identity(b, x);
            break;
        case 17:
            state = WAITING;
            return;
        case 18:
            console_byte((u8)*a);
            break;
        }
    }
}

/* One user key resumes one bounded slice. No queued characters survive
 * a program change, and the local pad cannot be read from machine RAM. */
void local_key(u8 c) {
    if (!waiting()) {
        console_byte(c);
        return;
    }
    r[code[4 * (pc - 1) + 1] >> 4] = c;
    run();
}

/* Check the complete candidate before the single publish point. */
static int publish(const u8 *hash) {
    if (!staged || staged % 4) return 0;
    u8 digest[32];
    sha256(staging, staged, digest);
    if (!same(digest, hash, 32)) return 0;
    for (u32 i = 0; i < staged; i += 4) {
        u32 op = staging[i];
        if (op > 18 || ((op == 9 || op == 10) && word(staging + i + 2) >= staged / 4)) return 0;
    }
    copy(code, staging, staged);
    size = staged;
    staged = 0;
    reset();
    return 1;
}

static int apply(u8 op, u32 offset, const u8 *p, u32 n, u8 *out) {
    switch (op) {
    case BEGIN:
    case APPEND:
        if (!n || offset != (op == BEGIN ? 0 : staged) || offset + n > sizeof(staging)) return -1;
        copy(staging + offset, p, n);
        staged = offset + n;
        break;
    case INSTALL:
        if (offset || n != 32 || !publish(p)) return -1;
        break;
    case WRITE:
        if (!n || offset + n > sizeof(ram)) return -1;
        copy(ram + offset, p, n);
        break;
    case READ:
        if (n != 1 || !p[0] || p[0] > BLOCK || offset + p[0] > sizeof(ram)) return -1;
        copy(out, ram + offset, p[0]);
        return p[0];
    case RUN:
        if (offset || n || (state != READY && state != YIELDED)) return -1;
        run();
        break;
    case RESTART:
        if (offset || n || !size) return -1;
        reset();
        break;
    default:
        return -1;
    }
    return 0;
}

/* SYNC has a fresh operator challenge. A duplicate returns the exact previous
 * receipt even after a new connection. A rejected request consumes no number. */
u32 exchange(const u8 *q, u32 n, u8 *reply) {
    if (n < 23 || n > REQUEST) return 0;
    u8 buf[RESPONSE + 1], tag[16];
    buf[0] = 'Q';
    copy(buf + 1, q, n - 16);
    sign_packet(key, buf, n - 15, tag);
    if (!same(tag, q + n - 16, 16)) return 0;
    u32 seq = word(q) | word(q + 2) << 16, op = q[4], offset = word(q + 5);
    if (cached && same(receipt, tag, 16)) {
        copy(reply, cache, cached);
        return cached;
    }
    int length = 0;
    if (op == SYNC) {
        if (seq || offset > 1 || n != 39) return 0;
        /* Ordinary status advertises the version. Older loaders return
         * no extension, so the client can avoid an unsupported query. */
        length = offset ? sizeof(health) : sizeof(health.version);
        copy(reply + 32, (const u8 *)&health, length);
    } else {
        length = seq == sequence && seq != 0xffffffff ? apply(op, offset, q + 7, n - 23, reply + 32)
                                                      : -1;
        if (length >= 0) {
            sequence++;
            copy(receipt, tag, 16);
        }
    }
    put(reply, sequence);
    put(reply + 2, sequence >> 16);
    reply[4] = length < 0;
    reply[5] = state;
    put(reply + 6, pc);
    put(reply + 8, size);
    put(reply + 10, staged);
    put(reply + 12, r[0]);
    put(reply + 14, r[0] >> 16);
    copy(reply + 16, receipt, 16);
    u32 m = 32 + (length > 0 ? length : 0);
    buf[0] = 'R';
    copy(buf + 1, tag, 16);
    copy(buf + 17, reply, m);
    sign_packet(key, buf, 17 + m, reply + m);
    if (op != SYNC && length >= 0) {
        cached = m + 16;
        copy(cache, reply, cached);
    }
    return m + 16;
}
