/* One local, reversible change of USB mouse driver. The ordinary open
 * never calls DisconnectController on another driver. No port reset,
 * parent traversal, recursive connect, exclusive open or class request. */
#include "input.h"

static const struct guid driver_id = {
    0x18a031ab, 0xb443, 0x4d1a, {0xa5, 0xc0, 12, 9, 0x26, 0x1e, 0x9f, 0x71}};
struct mouse_owner {
    void *device, *agent;
    struct binding *binding;
    struct usb *io;
    u8 face[9], ep[7];
};
static struct mouse_owner proposal, loan;
enum handback handback;

typedef u64 (*config_fn)(struct usb *, u8 *);
typedef u64 (*protocols_fn)(void *, struct guid ***, u64 *);
OFFSET(usb, config, 56);
OFFSET(services, maintenance, 296);
OFFSET(services, pool, 64);

/* Require a single interface, a single setting in use and one interrupt
 * input endpoint. Never use an address, device ID or product name. */
static int pointing(struct services *bs, struct mouse_owner *m) {
    struct usb *u = interface(bs, m->device, &usb_id);
    u8 config[9], *f = m->face, *e = m->ep;
    if (!u || !u->config || !u->interface || !u->endpoint || ((config_fn)u->config)(u, config) ||
        config[0] != 9 || config[1] != 2 || config[4] != 1 || !config[5] || u->interface(u, f) ||
        f[0] != 9 || f[1] != 4 || f[2] || f[3] || f[4] != 1 || f[5] != 3 || f[6] != 1 ||
        f[7] != 2 || u->endpoint(u, 0, e) || e[0] != 7 || e[1] != 5 || (e[2] & 0xf0) != 0x80 ||
        !(e[2] & 15) || e[3] != 3 || e[4] < 3 || e[4] > 64 || e[5] || !e[6])
        return 0;
    m->io = u;
    return 1;
}

/* DisconnectController can remove child controllers. Check every
 * protocol on this one handle before asking the named driver to stop. */
static int inspect_opens(struct services *bs, void *dev, const struct guid *id, void **driver) {
    info_fn info = (info_fn)bs->maintenance[0];
    free_fn release = (free_fn)bs->pool[1];
    struct opened *list = 0;
    u64 n = 0;
    if (!id || !info || !release || info(dev, id, &list, &n)) return 0;
    int ok = (!n || list) && n <= 256;
    for (u64 i = 0; ok && i < n; ++i) {
        const struct opened *p = list + i;
        if (p->attributes & (8 | 32)) ok = 0; /* BY_CHILD_CONTROLLER or EXCLUSIVE */
        if (driver && (p->attributes & 16)) {
            if (*driver || p->attributes != 16 || !p->agent || p->controller != dev ||
                p->count != 1)
                ok = 0;
            *driver = p->agent;
        }
    }
    if (list && release(list)) ok = 0;
    return ok;
}

static int childless(struct services *bs, void *dev) {
    protocols_fn protocols = (protocols_fn)bs->maintenance[1];
    free_fn release = (free_fn)bs->pool[1];
    struct guid **ids = 0;
    u64 n = 0;
    if (!protocols || !release || protocols(dev, &ids, &n)) return 0;
    int ok = ids && n && n <= 64;
    for (u64 i = 0; ok && i < n; ++i) ok = inspect_opens(bs, dev, ids[i], 0);
    if (ids && release(ids)) ok = 0;
    return ok;
}

static int same_mouse(struct services *bs, void *dev, const struct mouse_owner *prior) {
    struct mouse_owner now = {.device = dev};
    if (!dev || dev != prior->device || !pointing(bs, &now) || now.io != prior->io ||
        interface(bs, prior->agent, &driver_id) != prior->binding)
        return 0;
    for (unsigned i = 0; i < sizeof(now.face); ++i)
        if (now.face[i] != prior->face[i]) return 0;
    for (unsigned i = 0; i < sizeof(now.ep); ++i)
        if (now.ep[i] != prior->ep[i]) return 0;
    return 1;
}

int offered(void) {
    return proposal.device != 0;
}
int borrowed(void) {
    return loan.device != 0;
}
void cancel_offer(void) {
    proposal.device = 0;
}

const char *offer_mouse(struct services *bs, void *dev, void *our_image) {
    cancel_offer();
    struct mouse_owner m = {.device = dev};
    if (!dev || borrowed() || !bs->connect || !bs->disconnect)
        return "Handoff unavailable. Try 3 for a firmware pointer.";
    if (!pointing(bs, &m)) return "Handoff needs a standalone boot mouse.";
    if (!childless(bs, dev)) return "Cannot confirm this interface has no child devices.";
    if (!inspect_opens(bs, dev, &usb_id, &m.agent) || !m.agent || m.agent == our_image)
        return "Cannot identify one ordinary mouse driver.";
    m.binding = interface(bs, m.agent, &driver_id);
    if (!m.binding || m.binding->handle != m.agent || !m.binding->start || !m.binding->stop)
        return "The mouse driver cannot be restarted by this lab.";
    proposal = m;
    return "H  Borrow this mouse for raw input. R returns it to firmware. J  Try callbacks.";
}

int borrow_mouse(struct services *bs, void *dev, struct diagnostic *diag) {
    struct mouse_owner prior = proposal;
    cancel_offer();
    void *agent = 0;
    if (borrowed() || !same_mouse(bs, dev, &prior) || !childless(bs, dev) ||
        !inspect_opens(bs, dev, &usb_id, &agent) || agent != prior.agent) {
        diag->step = "MOUSE CHANGED";
        return 0;
    }
    loan = prior; /* Even a failed Stop may have released the interface. */
    diag->step = "STOP MOUSE DRIVER";
    diag->status = bs->disconnect(dev, agent, 0);
    if (diag->status) return 0;
    agent = 0;
    diag->step = "CHECK RELEASE";
    return same_mouse(bs, dev, &loan) && inspect_opens(bs, dev, &usb_id, &agent) && !agent;
}

/* Never reconnect an old binding to a replacement or displace another
 * claimant. Verify the actual open list even if ConnectController succeeds. */
enum handback return_mouse(struct services *bs) {
    if (!borrowed()) return UNCHANGED_OWNER;
    struct mouse_owner old = loan;
    loan.device = 0;
    void *dev = old.device, *agent = 0;
    if (!interface(bs, dev, &usb_id)) return REMOVED;
    if (!same_mouse(bs, dev, &old) || !inspect_opens(bs, dev, &usb_id, &agent)) return UNCONFIRMED;
    if (!agent) {
        void *drivers[] = {old.agent, 0};
        bs->connect(dev, drivers, 0, 0);
        if (!same_mouse(bs, dev, &old) || !inspect_opens(bs, dev, &usb_id, &agent))
            return UNCONFIRMED;
    }
    return agent == old.agent ? RETURNED : UNCONFIRMED;
}
