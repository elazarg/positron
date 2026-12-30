#define LOCAL_NOTE
#include "driver.h"
#include "../../../tools/boot_cycle/format.h"
#include "link.h"
#include "../file.c"

void sha256(const u8 *, u32, u8 *);
int retry_sync;
static const struct session *handoff(void *image) {
    struct loaded *app = interface(services, image, &loaded_id);
    if (!app || !app->options || ((u64)app->options & 7) ||
        app->options_size != sizeof(struct session))
        return 0;
    const struct session *s = app->options;
    return allowed(&s->source) && s->commit ? s : 0;
}

int can_restart(void *image) {
    const struct session *s = handoff(image);
    return s && s->usb_first && s->usb_first();
}

int sync_file(void *image) {
    if (!live && !retry_sync) return 0;
    int retry = retry_sync;
    live = retry_sync = 0;
    const struct session *s = handoff(image);
    if (!s) return 0;
    u8 hash[32];
    sha256(expected, SIZE, hash);
    if (retry) {
        if (!input_turn || !s->retry || device || !(device = s->retry(hash))) return 0;
        live = 1;
        if (!transfer(0, 0, 0)) return 0;
        live = 0;
    }
    void *old = device;
    device = 0;
    device = s->commit(old, hash, input_turn);
    if (!device) {
        retry_sync = input_turn && s->retry;
        return 0;
    }
    live = 1;
    return transfer(0, 0, 0);
}
