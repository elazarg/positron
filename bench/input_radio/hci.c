/* The ordinary receiver owns its host controller and never returns. Here
 * startup is bounded and each foreground turn handles at most one ACL PDU.
 * The Intel image selection, checks, upload, ATT and HMAC are shared. */
#include "radio.h"
struct diagnostics health;
u64 ticks_per_ms;
u32 hci_length;
static u8 event[257];
static u32 used, secure, started, connection, sent, operational;
static u64 activity, idle_limit, launch;

static u32 fragments;
void authenticated(u32 seq) {
    (void)seq;
    activity = ticks();
    idle_limit = ms(45000);
    observer.label = "BT MONITOR LIVE    B STOP";
}

/* HCI events can span several interrupt transfers. During firmware
 * download a Secure Send command instead has a single bulk response. */
static u32 receive_event(int bulk) {
    u8 data[64];
    unsigned n = bulk ? receive_bulk(data, 1) : receive_interrupt(data);
    if (!n) return 0;
    if (used + n > sizeof(event)) stop(0x305);
    copy(event + used, data, n);
    used += n;
    if (!bulk && (used < 2 || used < event[1] + 2u)) return 0;
    n = used;
    used = 0;
    if (n < 2 || n != event[1] + 2u) stop(0x306);
    if (event[0] == 0xff && n >= 4) {
        if (event[2] == 6 && n == 7) {
            if (event[3] || event[6]) stop(0x301);
            secure = 1;
        }
        if (event[2] == 2 && n == 9) started = 1;
    }
    if (event[0] == 0x3e && n >= 21 && event[2] == 1 && !event[3]) {
        connection = word(event + 4);
        sent = 0;
        activity = ticks();
        idle_limit = ms(15000);
        begin_link();
        observer.label = "BT CONNECTED       B STOP";
    }
    if (event[0] == 0x13 && n >= 7 && word(event + 3) == connection && word(event + 5)) sent = 0;
    if (event[0] == 5 && n >= 6 && word(event + 3) == connection) {
        end_link();
        connection = 0xffff;
        sent = 0;
    }
    return n;
}
void intel_wait(u32 boot) {
    phase(boot ? "WAIT BOOT" : "WAIT SECURE", fragments);
    u64 start = ticks();
    while (!(boot ? started : secure)) {
        if (!receive_event(0)) services->stall(200);
        if (ticks() - start > ms(4000)) stop(0x302 + boot);
    }
}
const u8 *hci(u32 op, const u8 *p, u32 n, u32 minimum) {
    u8 buf[258];
    if (n > 255) stop(0x304);
    if (!operational && ticks() - launch > ms(60000)) stop(0x309);
    put(buf, op);
    buf[2] = n;
    copy(buf + 3, p, n);
    if (op == 0xfc09) {
        ++fragments;
        if (fragments <= 2 || !(fragments % 128)) phase("SEND BLOCK", fragments);
        send_bulk(buf, n + 3);
        if (fragments <= 2 || !(fragments % 128)) phase("WAIT BLOCK", fragments);
    } else {
        phase("COMMAND", op);
        send_control(buf, n + 3);
        phase("WAIT EVENT", op);
    }
    if (op == 0xfc01) return 0;
    u64 start = ticks();
    for (;;) {
        u32 size = receive_event(op == 0xfc09);
        if (size >= 6 && event[0] == 14 && word(event + 3) == op) {
            if (event[5] || size < 5 + minimum) stop(0x40000000 | (op << 8) | event[5]);
            hci_length = size - 5;
            return event + 5;
        }
        if (ticks() - start > ms(2500)) stop(0x300000 | op);
        if (!size) services->stall(200);
    }
}

static void advertise(void) {
    const u8 on = 1;
    hci(0x200a, &on, 1, 1);
    if (connection == 0xffff) observer.label = "BT ADVERTISING     B STOP";
}

void start_radio(void) {
    launch = ticks();
    used = secure = started = operational = sent = 0;
    connection = 0xffff;
    fragments = 0;
    phase("COPY IMAGE", usb_product);
    firmware();
    intel_start();
    operational = 1;
    hci(0x0c03, 0, 0, 1);
    const u8 mask[8] = {0xff, 0xff, 0xfb, 0xff, 0x07, 0xf8, 0xbf, 0x20};
    const u8 le[8] = {1}, host[2] = {1, 0};
    hci(0x0c01, mask, 8, 1);
    hci(0x0c6d, host, 2, 1);
    hci(0x2001, le, 8, 1);
    const u8 params[15] = {160, 0, 160, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 7, 0};
    hci(0x2006, params, 15, 1);
    hci(0x2008, advert, 32, 1);
    advertise();
}
void stop_radio(void) {
    end_link();
    if (!operational) return;
    operational = 0;
    launch = ticks();
    hci(0x0c03, 0, 0, 1);
    end_link();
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
    put(response, connection);
    put(response + 2, size + 4);
    put(response + 4, size);
    put(response + 6, cid);
    send_bulk(response, size + 8);
    sent = 1;
}
void service_radio(void) {
    for (int i = 0; i < 8; ++i) {
        u32 prev = connection;
        if (!receive_event(0)) break;
        if (prev != 0xffff && connection == 0xffff) advertise();
    }
    if (connection == 0xffff) return;
    if (ticks() - activity > idle_limit) {
        u8 disconnect[6] = {6, 4, 3, 0, 0, 0x13};
        put(disconnect + 3, connection);
        end_link();
        send_control(disconnect, sizeof(disconnect));
        activity = ticks();
        return;
    }
    if (!sent) {
        u8 data[64];
        unsigned n = receive_bulk(data, 0);
        if (n) packet(data, n);
    }
}
