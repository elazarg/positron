/* One machine, resumed by a command or an awaited keystroke. Nothing supplied by a peer becomes an x86 pointer. */
#include "seed.h"

enum { EMPTY, READY, YIELDED, HALTED, FAULT, WAITING };
enum { SYNC, BEGIN, APPEND, INSTALL, WRITE, READ, RUN, RESTART, TRY, CONFIRM, ABORT, WRITE_RUN,
       ATTEST = 14 };
static struct machine {
    u8 ram[65536], code[4096];
    u32 r[16], pc, state, size;
} banks[2], *current = banks, *vm = banks;
static u8 staging[4096], key[16], receipt[16], cache[RESPONSE], proof[16];
static u32 staged, sequence, cached, queried;
static u64 started;

#ifndef BLE_SOURCE_ID
#define BLE_SOURCE_ID "0000000000000000"
#endif
struct diagnostics health = {.version = 3};

/* Only CONFIRM moves current. A failed trial leaves the entire previous
 * machine intact, including RAM, registers and instruction position. */
void trial_check(enum trial_result reason) {
    if (health.trial && (reason || ticks() - started >= ms(5000))) {
        vm = current;
        health.trial = 0;
        health.last_trial = reason ? reason : TRIAL_TIMEOUT;
        if (!reason) phase("OPERATOR", sequence);
    }
}

int waiting(void) {
    return vm->state == WAITING;
}

void local_pause(void) {
    if (waiting()) {
        vm->pc--;
        vm->state = YIELDED;
    }
}

void seed_init(const u8 *secret) {
    trial_check(TRIAL_REKEY);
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
    for (u32 i = 0; i < 16; i++) vm->r[i] = 0;
    vm->pc = 0;
    vm->state = READY;
}

static void run(void) {
    vm->state = YIELDED;
    for (u32 i = 0; i < 65536; i++) {
        if (vm->pc >= vm->size / 4) {
            vm->state = FAULT;
            health.faults++;
            health.fault_pc = vm->pc;
            trial_check(TRIAL_FAULT);
            return;
        }
        const u8 *p = vm->code + 4 * vm->pc++;
        u32 *a = &vm->r[p[1] >> 4], b = vm->r[p[1] & 15], x = word(p + 2);
        /* A startup test must yield or halt before requesting any I/O. */
        if (health.trial && p[0] >= 14 && p[0] != 15) {
            trial_check(TRIAL_IO);
            return;
        }
        switch (p[0]) {
        case 0:
            vm->state = HALTED;
            return;
        case 1: *a = x; break;
        case 2: *a = b + x; break;
        case 3: *a += b; break;
        case 4: *a -= b; break;
        case 5: *a *= b; break;
        case 6: *a ^= b; break;
        case 7: *a = vm->ram[(b + x) & 65535]; break;
        case 8: vm->ram[(b + x) & 65535] = *a; break;
        case 9: if (*a) vm->pc = x; break;
        case 10: if (!*a) vm->pc = x; break;
        case 11: *a = *a < b; break;
        case 12: *a <<= x & 31; break;
        case 13: *a >>= x & 31; break;
        case 14: plot(b, *a); break;
        case 15:
            return;
        case 16: *a = radio_identity(b, x); break;
        case 17:
            vm->state = WAITING;
            return;
        case 18: console_byte((u8)*a); break;
        case 19: *a = dimensions(); break;
        case 20: span(b, *a, x); break;
        }
    }
    trial_check(TRIAL_FUEL);
}

/* One user key resumes one bounded slice. No queued characters survive
 * a program change, and the local pad cannot be read from machine RAM. */
void local_key(u8 c) {
    if (!waiting()) {
        console_byte(c);
        return;
    }
    vm->r[vm->code[4 * (vm->pc - 1) + 1] >> 4] = c;
    run();
}

/* Check the complete candidate before the single publish point. */
static int publish(const u8 *hash, int trial) {
    if (!staged || staged % 4) return 0;
    u8 digest[32];
    sha256(staging, staged, digest);
    if (!same(digest, hash, 32)) return 0;
    for (u32 i = 0; i < staged; i += 4) {
        u32 op = staging[i];
        if (op > 20 || ((op == 9 || op == 10) && word(staging + i + 2) >= staged / 4)) return 0;
    }
    if (trial) {
        if (waiting()) return 0;
        vm = current == banks ? banks + 1 : banks;
        copy(vm->ram, current->ram, sizeof(vm->ram));
        queried = 0;
        started = ticks();
        health.trial = 1;
    }
    copy(vm->code, staging, staged);
    vm->size = staged;
    staged = 0;
    reset();
    if (trial) run();
    return 1;
}

static int apply(u8 op, u32 offset, const u8 *p, u32 n, u8 *out) {
    if (health.trial) {
        if (offset) return -1;
        if (op == ATTEST && n == 16) {
            sha256(vm->code, vm->size, health.program);
            copy(out, (const u8 *)&health, sizeof(health));
            return sizeof(health);
        }
        if (op == CONFIRM && queried && n == 16 && same(proof, p, 16))
            current = vm;
        else if (op != ABORT || n)
            return -1;
        trial_check(op == CONFIRM ? TRIAL_CONFIRMED : TRIAL_ABORTED);
        return 0;
    }
    if ((op == RUN || op == WRITE_RUN) && vm->state != READY && vm->state != YIELDED) return -1;
    switch (op) {
    case BEGIN:
    case APPEND:
        if (!n || offset != (op == BEGIN ? 0 : staged) || offset + n > sizeof(staging)) return -1;
        copy(staging + offset, p, n);
        staged = offset + n;
        break;
    case INSTALL:
    case TRY:
        if (offset || n != 32 || !publish(p, op == TRY)) return -1;
        break;
    case WRITE:
    case WRITE_RUN:
        if (!n || offset + n > sizeof(vm->ram)) return -1;
        copy(vm->ram + offset, p, n);
        if (op == WRITE_RUN) run();
        break;
    case READ:
        if (n != 1 || !p[0] || p[0] > BLOCK || offset + p[0] > sizeof(vm->ram)) return -1;
        copy(out, vm->ram + offset, p[0]);
        return p[0];
    case RUN:
        if (offset || n) return -1;
        run();
        break;
    case RESTART:
        if (offset || n || !vm->size) return -1;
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
    if (local_only || n < 23 || n > REQUEST) return 0;
    u8 buf[REQUEST + 1], tag[16];
    buf[0] = 'Q';
    copy(buf + 1, q, n - 16);
    sign_packet(key, buf, n - 15, tag);
    if (!same(tag, q + n - 16, 16)) return 0;
    u32 seq = word(q) | word(q + 2) << 16, op = q[4], offset = word(q + 5);
    if (cached && same(receipt, tag, 16)) {
        copy(reply, cache, cached);
        return cached;
    }
    trial_check(0);
    int length = 0;
    if (op == SYNC) {
        /* A signed reply bound to this offset opts into UPLOAD and WRITE_RUN.
         * Like ordinary status it cannot provide a trial confirmation proof. */
        if (offset == UPLOAD) offset = 0;
        if (seq || offset > 1 || n != 39) return 0;
        /* Ordinary status advertises the version. Older loaders return
         * no extension, so the client can avoid an unsupported query. */
        if (offset) sha256(vm->code, vm->size, health.program);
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
    reply[5] = vm->state;
    put(reply + 6, vm->pc);
    put(reply + 8, vm->size);
    put(reply + 10, staged);
    put(reply + 12, vm->r[0]);
    put(reply + 14, vm->r[0] >> 16);
    copy(reply + 16, receipt, 16);
    u32 m = 32 + (length > 0 ? length : 0);
    buf[0] = 'R';
    copy(buf + 1, tag, 16);
    copy(buf + 17, reply, m);
    sign_packet(key, buf, 17 + m, reply + m);
    if (op == ATTEST && length > 0) {
        copy(proof, reply + m, 16);
        queried = 1;
    }
    if (op != SYNC && length >= 0) {
        cached = m + 16;
        copy(cache, reply, cached);
    }
    return m + 16;
}
