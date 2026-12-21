/* Application authentication over the existing POSITRON characteristic.
 * A connection has a new challenge and its own sequence starting at zero.
 * No renderer, dashboard or program operation is present on this link. */
#include "radio.h"
enum { READ_FRAME = 0x80, CONTROL = 0x81 };
u32 local_only = 1;
u8 root_key[17];
pull_fn fetch_frame;
u8 *pending;
static u8 session[16], challenge[25];
static u32 sequence;

static u64 random_word(void) {
    for (unsigned i = 0; i < 32; ++i) {
        u64 x;
        u8 ok;
        __asm__ volatile("rdrand %0; setc %1" : "=r"(x), "=qm"(ok));
        if (ok && x && x != ~0ULL) return x;
    }
    stop(0x501);
}

void end_link(void) {
    local_only = 1;
    att_reset();
    for (unsigned i = 0; i < sizeof(session); ++i) ((volatile u8 *)session)[i] = 0;
}

void begin_link(void) {
    end_link();
    u64 nonce[2] = {random_word(), random_word()};
    if (nonce[0] == nonce[1]) stop(0x502);
    copy(challenge, (const u8 *)"POS1\1", 5);
    copy(challenge + 5, (u8 *)nonce, 16);
    sign_packet(root_key, challenge, 21, session);
    challenge[4] = 2;
    u8 check[16];
    sign_packet(root_key, challenge, 21, check);
    copy(challenge + 21, check, 4);
    sequence = local_only = 0;
}

static u32 number(const u8 *p) {
    return word(p) | word(p + 2) << 16;
}

u32 exchange(const u8 *p, u32 n, u8 *reply) {
    if (local_only || !fetch_frame || !pending) return 0;
    if (n == 5) {
        for (int i = 0; i < 5; ++i)
            if (p[i] != challenge[i]) return 0;
        copy(reply, challenge, sizeof(challenge));
        return sizeof(challenge);
    }
    if (n < 23 || n > 60 || word(p + 5) || number(p) != sequence || sequence == ~0u) return 0;
    int known = p[4] == READ_FRAME ? n == 31 : p[4] == CONTROL && n == 39;
    if (!known && (!development || observer.development != 1 ||
                   !((p[4] == 0x82 && n == 23) || (p[4] == 0x83 && n == 60))))
        return 0;
    u8 buf[1 + 5 + FRAME], tag[16];
    buf[0] = 'Q';
    copy(buf + 1, p, n - 16);
    sign_packet(session, buf, n - 15, tag);
    u32 different = 0;
    for (int i = 0; i < 16; ++i) different |= tag[i] ^ p[n - 16 + i];
    if (different) return 0;
    if (!known && !development->request(p, n, reply + 5)) return 0;
    ++sequence;
    put(reply, sequence);
    put(reply + 2, sequence >> 16);
    reply[4] = 0;
    /* This is the state BEFORE a command. Only a subsequent authenticated
     * observation can confirm a change. The lab validates every action. */
    if (known) {
        if (p[4] == CONTROL && observer.development != 2) copy(pending, p + 7, 16);
        fetch_frame(p[4] == READ_FRAME ? number(p + 7) : 0, p[4] == READ_FRAME ? number(p + 11) : 0,
                    reply + 5);
    }
    buf[0] = 'R';
    copy(buf + 1, reply, 5 + FRAME);
    sign_packet(session, buf, sizeof(buf), reply + 5 + FRAME);
    return 5 + FRAME + 16;
}
