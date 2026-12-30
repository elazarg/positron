#include "prompt.h"
extern const u8 shutdown_image[];
extern const u32 shutdown_image_bytes;
void reviewed_file(u8 *);
void retire_store(void);

/* Power is a terminal handoff. A firmware disconnect, even one reporting
 * failure, can invalidate the selector's handles. Never resume it then. */
static int end_storage(const struct workspace *w, const struct note *draft, int restart) {
    struct services *bs = editor_sys->bs;
    if (restart || !bs->load || !bs->start || !bs->unload || !available(editor_sys->runtime) ||
        !check_store(w, draft))
        return USB_REFUSED;
    void *image = 0;
    if (bs->load(0, editor_image, 0, (void *)shutdown_image, shutdown_image_bytes, &image) ||
        !image) {
        if (image) bs->unload(image);
        return USB_REFUSED;
    }
    struct loaded *child = interface(bs, image, &loaded_id);
    if (!child || child->parent != editor_image) {
        bs->unload(image);
        return USB_REFUSED;
    }
    reviewed_file(request_off.digest);
    request_off.magic = OFF_MAGIC;
    child->options = &request_off;
    child->options_size = sizeof(request_off);
    u64 status = bs->start(image, 0, 0);
    if (!request_off.detached) return USB_REFUSED;
    retire_store();
    if (status || !request_off.checked) return USB_UNCERTAIN;
    struct reset_table *rt = editor_sys->runtime;
    if (available(rt)) rt->reset(2, 0, 0, 0);
    return RETURNED;
}
