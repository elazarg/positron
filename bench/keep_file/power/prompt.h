#include "protocol.h"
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

static int end_storage(const struct workspace *, const struct note *);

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
