/* Keep the boot application resident through the driver's change of ownership. */
#include "driver.h"
#include "../../../tools/boot_cycle/path.h"
#include "link.h"
#define ACTIVE_NOTE
static void attach(struct loaded *, const struct ticket *);
#include "../local/chooser.c"

void *remount(struct services *, void *, void *, const struct ticket *, const u8 *);

/* Lose the old device before the first possible disconnect. It remains
 * invalid until the reopened partition has passed the boot check again. */
static void *commit(void *old, const u8 *hash) {
    if (!device || old != device || !bank_matches()) return 0;
    device = 0;
    device = remount(bs, parent, old, &local, hash);
    if (device && !bank_matches()) device = 0;
    return device;
}

static void attach(struct loaded *editor, const struct ticket *choice) {
    static struct session session;
    session.source = *choice;
    session.commit = commit;
    editor->options = &session;
    editor->options_size = sizeof(session);
}
