/* The signed trial bundles the portable lab's exact mouse module. The
 * confirmed dashboard stays in the other slot and resumes when we return. */
#include "../input_lab/monitor.h"

extern const u8 module[];
extern const u32 module_bytes;
static struct request task = {.abi = DRIVER_ABI, .operation = MOUSE};
static struct machine machine;
static struct inventory sample;
static struct desktop desktop;

static int clip(int value, unsigned range) {
    if (value < 0) return 0;
    return (unsigned)value < range ? value : (int)range - 1;
}

enum { BATCH = 64 };
enum map_exit { NO_EXIT, REFRESHED, INPUT_LOST, DISPLAY_FAILED, FINISHED };

/* Bound the work between keyboard and observer polls. Apply clipping to
 * every report in order and present both edges of a click, even in a burst. */
static enum map_exit run_map(struct system *s, struct companion *link) {
    discover(s, &machine, &sample);
    struct display *g = &machine.screen;
    if (!g->gop) return DISPLAY_FAILED;
    observe(&desktop, &sample);
    desktop.view = MAP;
    desktop.mouse_driver = IN_USE;
    describe(&desktop.facts.card[POINTER], WORKING, "LEARNED INPUT", "R returns to the trial.");
    struct cursor cursor = {.x = g->w / 2, .y = g->h / 2, .shown = 1};
    int redraw = 1, fresh = 1;
    unsigned clicked = 0;
    while (link->development == 1) {
        if (redraw) {
            if (!graphics_view(g, &desktop, &cursor, fresh)) return DISPLAY_FAILED;
            ++link->map_frames;
            /* A card is reported only after its selected frame was presented. */
            if (clicked) link->last_card = clicked;
            fresh = redraw = clicked = 0;
        }
        link->pump();
        if (link->development != 1) return FINISHED;
        struct key k;
        if (!s->in->read(s->in, &k)) {
            unsigned key = k.scan == 23 ? 27 : k.code == '\r' ? '\n' : k.code;
            cursor.pressed = 0;
            unsigned change = action(&desktop, key);
            if (change == REFRESH) return REFRESHED;
            redraw = !!change;
        }
        for (unsigned count = 1; count <= BATCH; ++count) {
            struct relative r;
            int read = task.mouse.report(&r);
            if (read < 0) return INPUT_LOST;
            if (!read) break;
            ++link->map_reports;
            if (count > link->max_batch) link->max_batch = count;
            cursor.x = clip(cursor.x + r.x, g->w);
            cursor.y = clip(cursor.y + r.y, g->h);
            redraw = 1;
            if (cursor.down == !!r.left) continue;
            unsigned key = hit(&desktop, g, cursor.x, cursor.y);
            if (r.left)
                cursor.pressed = key;
            else {
                if (key && key == cursor.pressed) {
                    if (action(&desktop, key) == REFRESH) return REFRESHED;
                    if (key >= '1' && key <= '0' + CARDS) clicked = key - '0';
                }
                cursor.pressed = 0;
            }
            cursor.down = !!r.left;
            break;
        }
        if (!redraw) s->bs->stall(3000);
    }
    return FINISHED;
}

/* Only the inferred pointer can set last_card. No text or key is reported. */
static void map(struct system *s, struct companion *link) {
    link->on_map = 1;
    link->last_card = 0;
    link->map_reports = link->map_frames = link->max_batch = 0;
    link->map_exit = NO_EXIT;
    link->map_exit = run_map(s, link);
    link->on_map = 0;
}

u64 efi_main(void *image, struct system *s) {
    static const struct guid path_id = {
        0x09576e91, 0x6d3f, 0x11d2, {0x8e, 0x39, 0, 0xa0, 0xc9, 0x69, 0x72, 0x3b}};
    struct services *bs = s->bs;
    if (!bs->stall || !bs->load || !bs->start || !bs->unload || !s->in || !s->in->read)
        return UNSUPPORTED;
    struct loaded *app = interface(bs, image, &loaded_id);
    if (!app || !app->device || !app->parent) return UNSUPPORTED;
    struct companion *link = interface(bs, app->parent, &companion_id);
    const u8 *path = interface(bs, app->device, &path_id);
    if (!link || link->development != 1 || !path) return UNSUPPORTED;
    /* This boot bypasses both normal entry points. The lab can wait for
     * its operator much longer than the firmware's boot watchdog. */
    if (!bs->watchdog || bs->watchdog(0, 0x10000, 0, 0)) return UNSUPPORTED;
    if (s->out && s->out->cursor) s->out->cursor(s->out, 0);
    void *handle = 0;
    if (bs->load(0, image, path, (void *)module, module_bytes, &handle) || !handle) {
        if (handle) bs->unload(handle);
        return UNSUPPORTED;
    }
    struct loaded *child = interface(bs, handle, &loaded_id);
    if (!child || child->parent != image || child->device != app->device) {
        bs->unload(handle);
        return UNSUPPORTED;
    }
    child->options = &task;
    child->options_size = sizeof(task);
    if (bs->start(handle, 0, 0) || task.result != PRESENT || !task.mouse.bind || !task.mouse.report)
        return UNSUPPORTED;
    while (task.mouse.bind()) {
        if (!link->pump) return UNSUPPORTED;
        map(s, link);
    }
    if (s->out && s->out->show) s->out->show(s->out, u"POSITRON   Returning to the dashboard\r\n");
    return 0;
}
