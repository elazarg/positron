/* One pinned module with an embedded EFI transport driver. The firmware
 * loads it from memory. There is no path search or additional disk file. */
#include "input.h"

extern const u8 provider[];
extern const u32 provider_bytes;
const struct access *io;
int load_provider(void *image, struct services *bs, struct loaded *parent, owner_fn query) {
    static const struct guid path_id = {
        0x09576e91, 0x6d3f, 0x11d2, {0x8e, 0x39, 0, 0xa0, 0xc9, 0x69, 0x72, 0x3b}};
    static struct access_request r;
    if (!parent || !parent->device || !bs->load || !bs->start || !bs->unload || !query) return 0;
    const u8 *path = interface(bs, parent->device, &path_id);
    void *handle = 0;
    if (!path || bs->load(0, image, path, (void *)provider, provider_bytes, &handle) || !handle) {
        if (handle) bs->unload(handle);
        return 0;
    }
    struct loaded *child = interface(bs, handle, &loaded_id);
    if (!child || child->parent != image || child->device != parent->device) {
        bs->unload(handle);
        return 0;
    }
    r = (struct access_request){ACCESS_ABI, query, 0};
    child->options = &r;
    child->options_size = sizeof(r);
    if (bs->start(handle, 0, 0) || !r.result) return 0;
    io = r.result;
    return 1;
}
