/* Only the one-boot development image has these operations. No packet
 * supplies file names, programs, driver commands, disk data or boot choices. */
#include "../input_radio/radio.h"
#include "../../tools/boot_cycle/format.h"

extern u8 sfi[3][832 * 1024], ddc[3][1024];
extern u32 sfi_size[3], ddc_size[3];
extern u32 radio_file(void *, const u16 *, u8 *, u32);
static u8 identity[56];

static int prepare(struct loaded *app) {
    if (!app->parent || !app->options || app->options_size != sizeof(struct ticket) ||
        ((u64)app->options & 7))
        return 0;
    const struct ticket *t = app->options;
    if (t->magic != TICKET_MAGIC || !t->sequence || t->slot >= 2 || t->kind != TRIAL_BOOT ||
        !t->running || t->length < 512 || t->length > WINDOW || t->length % 512)
        return 0;
    copy(identity, (const u8 *)"POSLAB02", 8);
    store32(identity + 8, t->sequence);
    store32(identity + 12, t->slot);
    store32(identity + 16, t->kind);
    store32(identity + 20, t->length);
    sha256(t->running, t->length, identity + 24);
    /* The existing paired stick already has all six files. The radio
     * checks the digest of the selected pair before using either. */
    const u16 *const names[][2] = {{u"\\EFI\\POSITRON\\BT0.SFI", u"\\EFI\\POSITRON\\BT0.DDC"},
                                   {u"\\EFI\\POSITRON\\BT16.SFI", u"\\EFI\\POSITRON\\BT16.DDC"},
                                   {u"\\EFI\\POSITRON\\BTAX.SFI", u"\\EFI\\POSITRON\\BTAX.DDC"}};
    for (unsigned i = 0; i < 3; ++i) {
        sfi_size[i] = radio_file(app->device, names[i][0], sfi[i], sizeof(sfi[i]));
        ddc_size[i] = radio_file(app->device, names[i][1], ddc[i], sizeof(ddc[i]));
    }
    return 1;
}
void firmware(void) {
}

/* A request to finish names the signed image, displayed trial and cue.
 * Return is acknowledged here. The foreground loop drains the response,
 * stops the input and radio services, then returns to the selector. */
static int manage(const u8 *p, u32 n, u8 *out) {
    int finish = p[4] == 0x83;
    if (n != (finish ? 23 + 37 : 23) || observer.development != 1) return 0;
    u8 frame[FRAME];
    fetch_frame(0, 0, frame);
    if (finish &&
        (!same(p + 7, identity + 24, 32) || !same(p + 39, frame + 6, 4) || p[43] != frame[18]))
        return 0;
    if (finish) observer.development = 2;
    copy(out, identity, sizeof(identity));
    copy(out + 56, frame + 6, 4);
    out[60] = frame[18];
    out[61] = finish;
    out[62] = observer.on_map;
    out[63] = observer.last_card;
    store32(out + 64, observer.map_reports);
    store32(out + 68, observer.map_frames);
    out[72] = observer.max_batch;
    out[73] = observer.map_exit;
    for (unsigned i = 74; i < FRAME; ++i) out[i] = 0;
    return 1;
}
static const struct development_api service = {prepare, manage};
const struct development_api *development = &service;
