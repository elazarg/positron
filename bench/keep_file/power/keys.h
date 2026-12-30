#include "protocol.h"
static void *editor_image;
static struct system *editor_sys;
static struct shutdown request_off;
enum { POWER = 2, UNSAVED, CANNOT, USB_REFUSED, USB_UNCERTAIN, RETURNED, RESTART, ROUTE_LOST };
#define DIRTY_HINT "Unsaved changes    /    Esc  Back to editor"
#define NEED_HINT "Need a checked draft and revision    /    Esc  Back to editor"
#define RETURN_HINT "Power request returned    /    Session in RAM"
static int end_storage(const struct workspace *, const struct note *, int);

static int power_key(struct key k, int visible, const struct workspace *w,
                     const struct note *draft) {
    if (ending >= POWER) {
#ifdef ACTIVE_NOTE
        int restart = ending == RESTART;
#else
        int restart = 0;
#endif
        int ask = ending == POWER || restart;
        ending = 0;
        if (ask && visible && !k.scan) {
            if (k.code == 'P' || k.code == 'p') ending = end_storage(w, draft, 0);
            if (restart && (k.code == 'R' || k.code == 'r')) ending = end_storage(w, draft, 1);
        }
        return 1;
    }
    if (k.scan != 20 || ending) return 0;
    if (visible) {
        ending = w->dirty ? UNSAVED : CANNOT;
        if (!locked && can_finish(w) && transport_ready()) ending = POWER;
#ifdef ACTIVE_NOTE
        if (ending == POWER && can_restart(editor_image)) ending = RESTART;
#endif
    }
    return 1;
}
