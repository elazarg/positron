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

void *remount(struct services *bs, void *image, void *old, const struct ticket *t,
              const u8 *expected, void (*turn)(int)) {
    if (!image || !old || !t || !allowed(t) || !t->path || !fixture_device(t) ||
        empty(t->binding, 32) || !expected || empty(expected, 32) || !bs || !bs->disconnect ||
        !bs->connect || !bs->handle || !bs->open || !bs->release || old != volume(bs, t))
        return 0;
    struct shutdown job = {.magic = OFF_MAGIC};
    copy(job.digest, expected, 32);
    struct link prior;
    transfer_turn = turn;
    int ok = synchronize(bs, image, t, &job, &prior);
    transfer_turn = 0;
    drive = 0;
    if (!ok) return 0;
    /* The EFI driver list is a preference. Check the actual binding
     * after recursive discovery of the partition and filesystem. */
    void *drivers[] = {prior.driver, 0};
    u32 n = t->path_size - 46;
    if (target(bs, &fs_id, t->path, t->path_size - 4) ||
        prior.usb != target(bs, &usb_id, t->path, n) || !model(interface(bs, prior.usb, &usb_id)) ||
        bs->connect(prior.usb, drivers, 0, 1) || prior.usb != target(bs, &usb_id, t->path, n) ||
        prior.usb != target(bs, &block_id, t->path, n) || owner(bs, prior.usb) != prior.driver ||
        !model(interface(bs, prior.usb, &usb_id)))
        return 0;
    return volume(bs, t);
}
