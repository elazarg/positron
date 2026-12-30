/* One verified driver handoff on one QEMU USB device. The only writes
 * are still firmware file writes in the editor. No stale volume handle
 * is looked up after DisconnectController. */
#include "driver.h"
#include "../../../tools/boot_cycle/path.h"
#define LOCAL_NOTE
#include "../source.h"
#include "../power/device.h"
#include "../power/handoff.h"

static const struct guid fs_id = {
    0x964e5b22, 0x6459, 0x11d2, {0x8e, 0x39, 0, 0xa0, 0xc9, 0x69, 0x72, 0x3b}};

static void *volume(struct services *bs, const struct ticket *t) {
    void *handle = target(bs, &fs_id, t->path, t->path_size - 4);
    const u8 *p = handle ? interface(bs, handle, &path_id) : 0;
    struct ticket observed;
    return boot_partition(&observed, p, t->path_size) && observed.path_size == t->path_size &&
                   same(t->path, p, t->path_size) && fixture_device(&observed)
               ? handle
               : 0;
}

/* One failed attempt. Retain identities, never an open protocol or volume. */
static struct recovery {
    struct link link;
    struct services *services;
    void *image;
    u8 saved[32], binding[32], path[70];
} pending;

static int detached(struct services *bs, const struct ticket *t, void *usb) {
    void *block = 0;
    return usb == target(bs, &usb_id, t->path, t->path_size - 46) &&
           !target(bs, &fs_id, t->path, t->path_size - 4) &&
           bs->handle(usb, &block_id, &block) == UNSUPPORTED;
}

static void *restore(struct services *bs, const struct ticket *t, struct link prior) {
    /* The EFI driver list is a preference. Check the actual binding
     * after recursive discovery of the partition and filesystem. */
    void *drivers[] = {prior.driver, 0};
    u32 n = t->path_size - 46;
    if (!detached(bs, t, prior.usb) || !model(interface(bs, prior.usb, &usb_id)) ||
        bs->connect(prior.usb, drivers, 0, 1) || prior.usb != target(bs, &usb_id, t->path, n) ||
        prior.usb != target(bs, &block_id, t->path, n) || owner(bs, prior.usb) != prior.driver ||
        !model(interface(bs, prior.usb, &usb_id)))
        return 0;
    return volume(bs, t);
}

int retry_possible(void) { return pending.link.usb != 0; }

/* Bulk-Only Transport 5.3.4, on the already checked virtual interface.
 * Reclaim BY_DRIVER. Never issue a bus or port reset. */
static int reset_transport(struct services *bs, void *image, void *h, const struct ticket *t) {
    void *object = 0;
    if (!detached(bs, t, h) || bs->open(h, &usb_id, &object, image, h, 0x10)) return 0;
    struct usb *u = object;
    int ok = model(u) && u->control;
    u8 commands[3][8] = {{0x21, 0xff}, {2, 1, 0, 0, input_ep}, {2, 1, 0, 0, output_ep}};
    for (u32 i = 0; i < 3 && ok; ++i) {
        u32 status = 0;
        ok = !u->control(u, commands[i], 2, 100, 0, 0, &status) && !status;
    }
    return !bs->release(h, &usb_id, image, h) && ok;
}

void *reacquire(struct services *bs, void *image, const struct ticket *t, const u8 *digest) {
    struct link prior = pending.link;
    pending.link = (struct link){0};
    if (!prior.usb || !prior.driver || !digest || !same(digest, pending.saved, 32) ||
        bs != pending.services || image != pending.image || !bs->connect || !bs->handle ||
        !bs->open || !bs->release || !t || !allowed(t) || !t->path || !fixture_device(t) ||
        !same(t->path, pending.path, sizeof(pending.path)) ||
        !same(t->binding, pending.binding, 32))
        return 0;
    if (error == BULK_TIMEOUT && !reset_transport(bs, image, prior.usb, t)) return 0;
    void *device = restore(bs, t, prior);
    if (device) error = 0;
    return device;
}

void *remount(struct services *bs, void *image, void *old, const struct ticket *t,
              const u8 *expected, void (*turn)(int)) {
    if (retry_possible() || !image || !old || !t || !allowed(t) || !t->path || !fixture_device(t) ||
        empty(t->binding, 32) || !expected || empty(expected, 32) || !bs || !bs->disconnect ||
        !bs->connect || !bs->handle || !bs->open || !bs->release || old != volume(bs, t))
        return 0;
    struct shutdown job = {.magic = OFF_MAGIC};
    copy(job.digest, expected, 32);
    struct link prior = {0};
    transfer_turn = turn;
    int ok = synchronize(bs, image, t, &job, &prior);
    transfer_turn = 0;
    drive = 0;
    if (!ok) {
        if (turn && prior.usb && (error == BULK_TIMEOUT || error == COMMAND_FAILED)) {
            pending.link = prior;
            pending.services = bs;
            pending.image = image;
            copy(pending.path, t->path, sizeof(pending.path));
            copy(pending.binding, t->binding, 32);
            copy(pending.saved, expected, 32);
        }
        return 0;
    }
    return restore(bs, t, prior);
}
