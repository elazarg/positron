/* Read-only firmware handles shared by the workspace and its optional drivers. */
#include "platform.h"

const struct guid pci_id = {
    0x4cf5b200, 0x68b8, 0x4ca5, {0x9e, 0xec, 0xb2, 0x3e, 0x3f, 0x50, 2, 0x9a}};
const struct guid usb_id = {
    0x2b2f68d6, 0x0cd2, 0x44cf, {0x8e, 0x8b, 0xbb, 0xa2, 0x0b, 0x1b, 0x5b, 0x75}};

void *interface(struct services *bs, void *handle, const struct guid *id) {
    void *p = 0;
    if (handle && bs->handle && !bs->handle(handle, id, &p)) return p;
    if (!handle && bs->protocol && !bs->protocol(id, 0, &p)) return p;
    return 0;
}

unsigned handles(struct services *bs, const struct guid *id, void **out, unsigned n,
                 unsigned *partial) {
    u64 size = n * sizeof(*out);
    if (!bs->locate) {
        *partial = 1;
        return 0;
    }
    u64 status = bs->locate(2, id, 0, &size, out);
    if (status == 0x800000000000000eULL) return 0; /* EFI_NOT_FOUND */
    if (status || size > n * sizeof(*out) || size % sizeof(*out)) {
        *partial = 1;
        return 0;
    }
    return (unsigned)(size / sizeof(*out));
}
