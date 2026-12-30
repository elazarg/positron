#include "protocol.h"
extern const u8 shutdown_image[];
extern const u32 shutdown_image_bytes;
void reviewed_file(u8 *);
void retire_store(void);

static void *editor_image;
static struct system *editor_sys;
static struct shutdown request_off;
enum { POWER = 2, UNSAVED, CANNOT, USB_REFUSED, USB_UNCERTAIN, RETURNED };

static const char *power_text(void) {
    switch (ending) {
    case POWER:
        return "Sync USB and power off?    P  Power off    Esc  Cancel";
    case UNSAVED:
        return "Unsaved changes    /    Esc  Back to editor";
    case CANNOT:
        return "Need a checked draft and revision    /    Esc  Back to editor";
    case USB_REFUSED:
        return "USB check failed    /    Power off cancelled    /    Esc  Back";
    case USB_UNCERTAIN:
        return "USB not confirmed    /    Session in RAM    /    No power off";
    case RETURNED:
        return "Power request returned    /    Session in RAM";
    }
    return 0;
}

/* Power is a terminal handoff. A firmware disconnect, even one reporting
 * failure, can invalidate the selector's handles. Never resume it then. */
static int end_storage(const struct workspace *w, const struct note *draft) {
    struct services *bs = editor_sys->bs;
    if (!bs->load || !bs->start || !bs->unload || !available(editor_sys->runtime) ||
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

static int power_key(struct key k, int visible, const struct workspace *w,
                     const struct note *draft) {
    if (ending >= POWER) {
        int ask = ending == POWER;
        ending = 0;
        if (ask && visible && !k.scan && (k.code == 'P' || k.code == 'p'))
            ending = end_storage(w, draft);
        return 1;
    }
    if (k.scan != 20 || ending) return 0;
    if (visible) {
        ending = w->dirty ? UNSAVED : CANNOT;
        if (!locked && can_finish(w) && transport_ready()) ending = POWER;
    }
    return 1;
}
