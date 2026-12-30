static int can_restart(void *image) {
    (void)image;
    return 0;
}
#include "keys.h"

static const char *power_text(void) {
    switch (ending) {
    case POWER:
        return "Sync USB and power off?    P  Power off    Esc  Cancel";
    case UNSAVED:
        return DIRTY_HINT;
    case CANNOT:
        return NEED_HINT;
    case USB_REFUSED:
        return "USB check failed    /    Power off cancelled    /    Esc  Back";
    case USB_UNCERTAIN:
        return "USB not confirmed    /    Session in RAM    /    No power off";
    case RETURNED:
        return RETURN_HINT;
    }
    return 0;
}
