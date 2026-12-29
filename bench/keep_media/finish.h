/* Keyboard end of session for the disposable direct-USB guest only.
 * A prompt is never consent. Recheck storage on the separate final key. */
struct runtime {
    struct header header;
    void *prior[10];
    void (*reset)(u32, u64, u64, const void *);
};
OFFSET(runtime, reset, 104);
enum ending { EDITING, UNSAVED, BLOCKED, ASK, READ_FAILED, SYNC_FAILED, RETURNED };
static enum ending ending;
static struct runtime *runtime;
static int store_stale;
static int (*stop_pointer)(void);

static int power_available(void) {
    return direct_usb && transport_ready() && runtime &&
           runtime->header.signature == 0x56524553544e5552ULL &&
           runtime->header.size >= sizeof(*runtime) && runtime->reset;
}

static int in_menu(enum ending mode) {
    return mode == ASK || mode == BLOCKED || mode == UNSAVED;
}

static const char *end_status(void) {
    switch (ending) {
    case UNSAVED:
        return "Unsaved changes    /    Esc  Back to editor";
    case BLOCKED:
        return "Need a checked draft and revision    /    Esc  Back to editor";
    case ASK:
        return "End session?    P  Power off    R  Restart    Esc  Cancel";
    case READ_FAILED:
        return "Storage check failed    /    Session still open";
    case SYNC_FAILED:
        return "USB did not finish    /    Session still open";
    case RETURNED:
        return "Firmware returned    /    USB stopped    /    Edits in RAM";
    case EDITING:
        return 0;
    }
    return 0;
}

static int end_key(struct key k, int shown, const struct workspace *w, const struct note *draft) {
    enum ending previous = ending;
    if (previous == RETURNED) return 0;
    ending = EDITING;
    if (in_menu(previous)) {
        if (previous != ASK || !shown || k.scan || !power_available()) return 1;
        int restart = k.code == 'r' || k.code == 'R';
        if (!restart && k.code != 'p' && k.code != 'P') return 1;
        store_stale = !check_store(w, draft);
        if (store_stale)
            ending = READ_FAILED;
        else if (!finish_usb() || (stop_pointer && !stop_pointer()))
            ending = SYNC_FAILED;
        else {
            runtime->reset(restart ? 0 : 2, 0, 0, 0);
            ending = RETURNED;
        }
        return 1;
    }
    if (k.scan != 20) return 0; /* F10 */
    if (shown && power_available())
        ending = w->dirty ? UNSAVED : can_finish(w) ? ASK : BLOCKED;
    return 1;
}
