/* QEMU-only USB fixture. Ask for one exact path, never enumerate storage.
 * Neither release media nor the portable workspace include this adapter. */
#include "driver.h"
#include "journal.h"

OFFSET(services, path, 184);
static const struct guid block_id = {
    0x964e5b21, 0x6459, 0x11d2, {0x8e, 0x39, 0, 0xa0, 0xc9, 0x69, 0x72, 0x3b}};
static const struct guid path_id = {
    0x09576e91, 0x6d3f, 0x11d2, {0x8e, 0x39, 0, 0xa0, 0xc9, 0x69, 0x72, 0x3b}};
static struct services *services;
void (*input_turn)(int before);
static void *selected;
static u8 path[28];
static const u8 magic[] = "USBNOTE1";
static _Alignas(SECTOR) u8 witness[SECTOR];

static void *target(struct services *bs, const struct guid *kind) {
    if (!bs || !bs->path) return 0;
    u64 (*locate)(const struct guid *, u8 **, void **) = bs->path;
    u8 *p = path;
    void *handle = 0;
    if (locate(kind, &p, &handle) || p != path + 24) return 0;
    return handle;
}

static u32 little(const u8 *p) { return p[0] | (u32)p[1] << 8 | (u32)p[2] << 16 | (u32)p[3] << 24; }
static void bind_device(void *image);

static int candidate(struct services *bs) {
    selected = target(bs, &usb_id);
    struct usb *usb = selected ? interface(bs, selected, &usb_id) : 0;
    u8 d[18];
    return usb && usb->descriptor && !usb->descriptor(usb, d) && d[0] == 18 && d[1] == 1 &&
           d[8] == 0xf4 && d[9] == 0x46 && d[10] == 1 && !d[11];
}

void bind_fixture(void *image, struct services *bs) {
    struct loaded *app = interface(bs, image, &loaded_id);
    const u8 *p = app && app->device ? interface(bs, app->device, &path_id) : 0;
    /* ACPI root, PCI device 6, interface zero on port 1, GPT partition.
     * Retain the firmware's root port bank, use only its second socket. */
    if (!p || p[0] != 2 || p[1] != 1 || p[2] != 12 || p[3] || little(p + 4) != 0x0a0341d0 ||
        little(p + 8) || p[12] != 1 || p[13] != 1 || p[14] != 6 || p[15] || p[16] || p[17] != 6 ||
        p[18] != 3 || p[19] != 5 || p[20] != 6 || p[21] || (p[22] != 0 && p[22] != 4) || p[23] ||
        p[24] != 4 || p[25] != 1)
        return;
    for (unsigned i = 0; i < 24; ++i)
        path[i] = p[i];
    ++path[22];
    path[24] = 127;
    path[25] = 255;
    path[26] = 4;
    if (!candidate(bs)) return;
    services = bs;
    bind_device(image);
}

static int identity(void) {
    for (unsigned i = 0; i < SECTOR; ++i) {
        u8 expected = i < 8 ? magic[i] : i < 24 ? trial_id[i - 8] : 0;
        if (witness[i] != expected) return 0;
    }
    return 1;
}

static int region(unsigned s) { return s == FIRST || s == SECOND || s == REVISION; }
