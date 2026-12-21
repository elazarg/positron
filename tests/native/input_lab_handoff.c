/* A USB class binding that can refuse to stop or be replaced. The only
 * permitted disconnect names the same single mouse and class driver. */
#include <assert.h>
#include <stdlib.h>
#include <string.h>
#include "input.h"

static int mouse, image, agent, other, hub;
static struct usb device, replacement;
static struct binding driver;
static u8 config[] = {9, 2, 34, 0, 1, 1, 0, 128, 20};
static u8 face[] = {9, 4, 0, 0, 1, 3, 1, 2, 0};
static u8 ep[] = {7, 5, 0x81, 3, 8, 0, 10};
static struct guid extra;
static struct opened one = {&agent, &mouse, 16, 1};
static unsigned opens = 1, child, absent, substitute, decline_stop, ignored, failed, stopped,
                restarted, no_info, allocated;
static struct diagnostic diag;

static u64 configuration(struct usb *u, u8 *out) {
    assert(u == &device || u == &replacement);
    memcpy(out, config, sizeof(config));
    return 0;
}
static u64 details(struct usb *u, u8 *out) {
    assert(u == &device || u == &replacement);
    memcpy(out, face, sizeof(face));
    return 0;
}
static u64 endpoint(struct usb *u, u8 index, u8 *out) {
    assert((u == &device || u == &replacement) && !index);
    memcpy(out, ep, sizeof(ep));
    return 0;
}
static u64 lookup(void *dev, const struct guid *id, void **out) {
    if (dev == &mouse && id == &usb_id && !absent) {
        *out = substitute ? &replacement : &device;
        return 0;
    }
    if (dev == &agent && id->a == 0x18a031ab) {
        *out = &driver;
        return 0;
    }
    return UNSUPPORTED;
}
static u64 release(void *p) {
    assert(p && allocated);
    free(p);
    --allocated;
    return 0;
}
static u64 protocols(void *dev, const struct guid ***list, u64 *count) {
    assert(dev == &mouse);
    ++allocated;
    *list = malloc(2 * sizeof(**list));
    assert(*list);
    (*list)[0] = &usb_id;
    (*list)[1] = &extra;
    *count = 2;
    return 0;
}
static u64 info(void *dev, const struct guid *id, struct opened **list, u64 *count) {
    assert(dev == &mouse);
    if (no_info) return UNSUPPORTED;
    assert(id == &usb_id || id == &extra);
    *count = id == &usb_id ? opens : child;
    if (!*count) return 0;
    ++allocated;
    *list = malloc(sizeof(**list) * (*count));
    assert(*list);
    for (unsigned i = 0; i < *count; ++i)
        (*list)[i] = id == &usb_id ? one : (struct opened){&other, &hub, 8, 1};
    return 0;
}
static u64 stop(struct binding *b, void *dev, u64 n, void **children) {
    (void)b;
    (void)dev;
    (void)n;
    (void)children;
    assert(0);
    return UNSUPPORTED;
}
static u64 start(struct binding *b, void *dev, void *path) {
    (void)b;
    (void)dev;
    (void)path;
    assert(0);
    return UNSUPPORTED;
}
static u64 disconnect(void *dev, void *who, void *children) {
    assert(dev == &mouse && who == &agent && !children && opens == 1 && !child);
    ++stopped;
    if (!decline_stop && !ignored) opens = 0;
    return decline_stop ? UNSUPPORTED : 0;
}
static u64 connect(void *dev, void **order, void *path, u8 recurse) {
    assert(dev == &mouse && order && order[0] == &agent && !order[1] && !path && !recurse);
    assert(!opens && !absent && !substitute);
    ++restarted;
    if (!failed) opens = 1;
    return 0;
}
static struct services bs = {.handle = lookup,
                             .pool = {0, release},
                             .maintenance = {info, protocols, 0},
                             .connect = connect,
                             .disconnect = disconnect};
static void offer(void) {
    assert(!borrowed() && offer_mouse(&bs, &mouse, &image, &diag) && offered() && !allocated);
}
static void take(void) {
    offer();
    assert(borrow_mouse(&bs, &mouse, &diag));
    assert(borrowed() && !offered() && !opens && !allocated);
}
static void reject(void) {
    assert(offer_mouse(&bs, &mouse, &image, &diag) && !borrowed() && !offered() && !allocated);
}
int main(void) {
    device = (struct usb){.config = configuration, .interface = details, .endpoint = endpoint};
    replacement = device;
    driver = (struct binding){.handle = &agent, .start = start, .stop = stop};
    assert(!borrow_mouse(&bs, &mouse, &diag));
    config[4] = 2;
    reject();
    config[4] = 1; /* Composite device */
    for (unsigned i = 0; i < 8; ++i) {
        face[i] ^= 1;
        reject();
        face[i] ^= 1;
    }
    face[5] = 8;
    reject();
    face[5] = 9;
    reject();
    face[5] = 3;
    ep[2] = 1;
    reject();
    ep[2] = 0x81;
    no_info = 1;
    reject();
    assert(!strcmp(diag.step, "OPEN INFO") && diag.status == UNSUPPORTED);
    no_info = 0;
    extra.a = 0x31878c87;
    child = 1;
    reject();
    assert(!strcmp(diag.step, "CHILD CONTROLLER") && diag.detail == extra.a);
    child = 0;
    opens = 0;
    reject();
    opens = 2;
    reject();
    opens = 1;
    one.count = 2;
    reject();
    one.count = 1;
    one.attributes = 48;
    reject();
    assert(!strcmp(diag.step, "EXCLUSIVE OPEN") && diag.detail == usb_id.a);
    one.attributes = 16;
    one.controller = &hub;
    reject();
    one.controller = &mouse;
    one.agent = &image;
    reject();
    one.agent = &agent;
    driver.handle = &other;
    reject();
    driver.handle = &agent;
    offer();
    cancel_offer();
    assert(!borrow_mouse(&bs, &mouse, &diag));
    offer();
    child = 1;
    assert(!borrow_mouse(&bs, &mouse, &diag));
    child = 0;
    offer();
    ep[2] = 0x82;
    assert(!borrow_mouse(&bs, &mouse, &diag));
    ep[2] = 0x81;
    offer();
    one.agent = &other;
    assert(!borrow_mouse(&bs, &mouse, &diag));
    one.agent = &agent;
    offer();
    assert(!borrow_mouse(&bs, &hub, &diag));
    assert(!stopped && !restarted && !allocated);
    take();
    assert(return_mouse(&bs) == RETURNED && stopped == 1 && restarted == 1 && opens == 1);
    assert(return_mouse(&bs) == UNCHANGED_OWNER);
    offer();
    decline_stop = 1;
    assert(!borrow_mouse(&bs, &mouse, &diag) && diag.status == UNSUPPORTED);
    assert(return_mouse(&bs) == RETURNED && restarted == 1);
    decline_stop = 0;
    offer();
    ignored = 1;
    assert(!borrow_mouse(&bs, &mouse, &diag));
    assert(return_mouse(&bs) == RETURNED && restarted == 1);
    ignored = 0;
    take();
    absent = 1;
    assert(return_mouse(&bs) == REMOVED && restarted == 1);
    absent = 0;
    opens = 1;
    take();
    substitute = 1;
    assert(return_mouse(&bs) == UNCONFIRMED && restarted == 1);
    substitute = 0;
    opens = 1;
    take();
    one.agent = &other;
    opens = 1;
    assert(return_mouse(&bs) == UNCONFIRMED && restarted == 1);
    one.agent = &agent;
    take();
    failed = 1;
    assert(return_mouse(&bs) == UNCONFIRMED && restarted == 2 && !allocated);
    assert(!borrowed() && !offered());
}
