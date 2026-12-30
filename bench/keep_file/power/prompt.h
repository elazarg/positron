#include "protocol.h"
static void *editor_image;
static struct system *editor_sys;
static struct shutdown request_off;
enum { POWER = 2, UNSAVED, CANNOT, USB_REFUSED, USB_UNCERTAIN, RETURNED };

static const char *power_text(void) {
    switch (ending) {
    case POWER:
#ifdef ACTIVE_NOTE
        return "Sync USB?    R  Restart    P  Power off    Esc  Cancel";
#else
        return "Sync USB and power off?    P  Power off    Esc  Cancel";
#endif
    case UNSAVED:
        return "Unsaved changes    /    Esc  Back to editor";
    case CANNOT:
        return "Need a checked draft and revision    /    Esc  Back to editor";
    case USB_REFUSED:
#ifdef ACTIVE_NOTE
        return "USB check failed    /    Request cancelled    /    Esc  Back";
    case USB_UNCERTAIN:
        return "USB not confirmed    /    Session in RAM    /    No restart or power off";
#else
        return "USB check failed    /    Power off cancelled    /    Esc  Back";
    case USB_UNCERTAIN:
        return "USB not confirmed    /    Session in RAM    /    No power off";
#endif
    case RETURNED:
        return "Power request returned    /    Session in RAM";
    }
    return 0;
}

static int end_storage(const struct workspace *, const struct note *, int);

static int power_key(struct key k, int visible, const struct workspace *w,
                     const struct note *draft) {
    if (ending >= POWER) {
        int ask = ending == POWER;
        ending = 0;
        if (ask && visible && !k.scan) {
            if (k.code == 'P' || k.code == 'p') ending = end_storage(w, draft, 0);
#ifdef ACTIVE_NOTE
            if (k.code == 'R' || k.code == 'r') ending = end_storage(w, draft, 1);
#endif
        }
        return 1;
    }
    if (k.scan != 20 || ending) return 0;
    if (visible) {
        ending = w->dirty ? UNSAVED : CANNOT;
        if (!locked && can_finish(w) && transport_ready()) ending = POWER;
    }
    return 1;
}
