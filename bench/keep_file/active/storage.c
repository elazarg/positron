#define LOCAL_NOTE
#include "driver.h"
#include "../../../tools/boot_cycle/format.h"
#include "link.h"
#include "../file.c"

void sha256(const u8 *, u32, u8 *);
int sync_file(void *image) {
    if (!live) return 0;
    live = 0;
    struct loaded *app = interface(services, image, &loaded_id);
    if (!app || !app->options || ((u64)app->options & 7) ||
        app->options_size != sizeof(struct session))
        return 0;
    const struct session *s = app->options;
    if (!allowed(&s->source) || !s->commit) return 0;
    u8 hash[32];
    sha256(expected, SIZE, hash);
    void *old = device;
    device = 0;
    device = s->commit(old, hash, input_turn);
    if (!device) return 0;
    live = 1;
    return transfer(0, 0, 0);
}
