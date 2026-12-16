/* Bluetooth USB primary interface. One LE peripheral connection, legacy
 * advertising and one in-flight ACL reply. No BR/EDR or key storage. */
#include "seed.h"
extern const u8 advert[32];
extern u32 att(const u8 *, u32, u8 *);
extern void att_reset(void);
extern void intel_start(void);
static u8 event[257];
static u32 partial, source;
u32 hci_length;
static u32 connection = 0xffff, booting = 1, sent, secure, started, tune;
static u64 activity, idle_limit;

/* Discovery, ATT reads and invalid messages cannot extend a connection.
 * Allow more time between commands once the operator has authenticated. */
void authenticated(u32 next) {
    activity = ticks();
    if (idle_limit == ms(15000)) tune = 1;
    idle_limit = ms(45000);
    show_auth(next);
}

static u32 event_poll(void) {
    /* The AX211 version event spans several interrupt packets. Secure
     * Send acknowledgements on bulk IN are separate complete events. */
    u8 packet[64];
    if (!partial) source = 3;
    u32 n = usb_receive(source, packet);
    if (!n && !partial && booting) {
        source = 5;
        n = usb_receive(source, packet);
    }
    if (!n) return 0;
    if (partial + n > sizeof(event)) stop(0x305);
    copy(event + partial, packet, n);
    partial += n;
    if (partial < 2 || partial < event[1] + 2u) return 0;
    n = partial;
    partial = 0;
    if (n != event[1] + 2u) stop(0x306);
    if (event[0] == 0xff && n >= 4) {
        if (event[2] == 6 && n == 7) {
            if (event[3] || event[6]) stop(0x301);
            secure = 1;
        }
        if (event[2] == 2 && n == 9) started = 1;
    }
    if (event[0] == 0x3e && n >= 21 && event[2] == 1 && !event[3]) {
        connection = word(event + 4);
        health.connections++;
        sent = tune = 0;
        activity = ticks();
        idle_limit = ms(15000);
        att_reset();
        phase("CONNECTED", connection);
    }
    if (event[0] == 0x13 && n >= 7 && word(event + 3) == connection && word(event + 5)) sent = 0;
    return n;
}

void intel_wait(u32 boot) {
    u64 start = ticks();
    while (!(boot ? started : secure)) {
        event_poll();
        if (ticks() - start > ms(4000)) stop(0x302 + boot);
    }
}

const u8 *hci(u32 op, const u8 *p, u32 n, u32 minimum) {
    u8 buf[258];
    if (n > 255) stop(0x304);
    put(buf, op);
    buf[2] = n;
    copy(buf + 3, p, n);
    if (op == 0xfc09)
        usb_send(buf, n + 3);
    else
        usb_control(buf, n + 3);
    if (op == 0xfc01) return 0;
    u64 start = ticks();
    for (;;) {
        u32 size = event_poll();
        if (size >= 6 && event[0] == 14 && word(event + 3) == op) {
            if (event[5] || size < 5 + minimum) stop(0x40000000 | (op << 8) | event[5]);
            hci_length = size - 5;
            return event + 5;
        }
        if (ticks() - start > ms(2500)) stop(0x300000 | op);
    }
}

static void advertise(void) {
    trial_check(TRIAL_LINK);
    const u8 enable = 1;
    hci(0x200a, &enable, 1, 1);
    if (connection == 0xffff) phase("ADVERTISING", 0);
}

static void packet(const u8 *p, u32 n) {
    if (n < 9 || (word(p) & 0xfff) != connection || (p[1] & 0x30) == 0x10 || word(p + 2) != n - 4 ||
        word(p + 4) != n - 8)
        return;
    u8 response[31];
    u32 size = 0, cid = word(p + 6);
    if (cid == 4) size = att(p + 8, n - 8, response + 8);
    if (cid == 6 && p[8] == 1) {
        response[8] = 5;
        response[9] = 5;
        size = 2;
    }
    if (!size) return;
    put(response, connection); /* first non-flushable packet */
    put(response + 2, size + 4);
    put(response + 4, size);
    put(response + 6, cid);
    usb_send(response, size + 8);
    sent = 1;
}

void radio_loop(void) {
    phase("HCI", 0);
    intel_start();
    booting = 0;
    hci(0x0c03, 0, 0, 1);
    const u8 mask[8] = {0xff, 0xff, 0xfb, 0xff, 0x07, 0xf8, 0xbf, 0x20};
    const u8 le[8] = {1};
    const u8 host[2] = {1, 0};
    hci(0x0c01, mask, 8, 1);
    hci(0x0c6d, host, 2, 1);
    hci(0x2001, le, 8, 1);
    const u8 params[15] = {160, 0, 160, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 7, 0};
    hci(0x2006, params, 15, 1);
    hci(0x2008, advert, 32, 1);
    advertise();
    u64 keyboard = ticks();
    for (;;) {
        int revoke = 0;
        if (ticks() - keyboard > ticks_per_ms / 2) {
            keyboard = ticks();
            trial_check(0);
            if (keyboard_step()) {
                att_reset();
                rekey();
                if (connection == 0xffff) phase("ADVERTISING", 0);
                revoke = 1;
            }
        }
        u32 n = event_poll();
        if (n >= 6 && event[0] == 5 && word(event + 3) == connection) {
            connection = 0xffff;
            sent = 0;
            att_reset();
            advertise();
        }
        if (!sent && connection != 0xffff && tune && !revoke) {
            /* LE signalling, one connection parameter request per authenticated
             * link. 15 ms interval, zero skipped events, 5 s timeout. The
             * central can decline or ignore it without blocking ATT. */
            u8 update[20] = {0, 0, 16, 0, 12, 0, 5, 0, 0x12, 1, 8, 0, 12, 0, 12, 0, 0, 0, 0xf4, 1};
            put(update, connection);
            usb_send(update, sizeof(update));
            sent = 1;
            tune = 0;
        }
        if (!sent && connection != 0xffff) {
            u8 p[64];
            n = usb_receive(5, p);
            if (n) packet(p, n);
        }
        if (connection != 0xffff && (revoke || ticks() - activity > idle_limit)) {
            u8 disconnect[6] = {6, 4, 3, 0, 0, 0x13};
            put(disconnect + 3, connection);
            usb_control(disconnect, 6);
            activity = ticks();
        }
        __asm__ volatile("pause");
    }
}
