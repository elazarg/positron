/* Keep the boot application resident through the driver's change of ownership. */
#include "driver.h"
#include "../../../tools/boot_cycle/path.h"
#include "link.h"
#define ACTIVE_NOTE
static void attach(struct loaded *, const struct ticket *);
static void (*keys)(int);
#include "../local/chooser.c"
#include "route.h"

void *remount(struct services *, void *, void *, const struct ticket *, const u8 *, void (*)(int));

static struct session session;
int retry_possible(void);
void *reacquire(struct services *, void *, const struct ticket *, const u8 *);

static void *retry(const u8 *hash) {
    session.retry = 0;
    if (device) return 0;
    device = reacquire(bs, parent, &local, hash);
    return device;
}

/* Lose the old device before the first possible disconnect. It remains
 * invalid until the reopened partition has passed the boot check again. */
static void *commit(void *old, const u8 *hash, void (*turn)(int)) {
    if (!device || old != device) return 0;
    keys = turn;
    int matches = bank_matches();
    device = 0;
    if (matches) device = remount(bs, parent, old, &local, hash, turn);
    if (!device && retry_possible()) session.retry = retry;
    if (device && !bank_matches()) device = 0;
    keys = 0;
    return device;
}

static void attach(struct loaded *editor, const struct ticket *choice) {
    session.source = *choice;
    session.commit = commit;
    session.usb_first = remember_route(editor->system, choice) ? usb_first : 0;
    editor->options = &session;
    editor->options_size = sizeof(session);
}
