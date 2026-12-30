/* Standalone guest boot file. Two built-in applications, no executable
 * supplied by the filesystem. Always preserve the usual startup path. */
#include "driver.h"
#include "../../../tools/boot_cycle/path.h"
#define LOCAL_NOTE
#include "../source.h"
#include "../power/device.h"
#include "../../../gate/x86/portable/graphics.c"

extern const u8 startup_image[], notebook_image[], expected_bank[32];
extern const u32 startup_image_bytes, notebook_image_bytes;
static const struct guid path_id = {
    0x09576e91, 0x6d3f, 0x11d2, {0x8e, 0x39, 0, 0xa0, 0xc9, 0x69, 0x72, 0x3b}};
static const struct guid fs_id = {
    0x964e5b22, 0x6459, 0x11d2, {0x8e, 0x39, 0, 0xa0, 0xc9, 0x69, 0x72, 0x3b}};
static const struct guid graphics_id = {
    0x9042a9de, 0x23dc, 0x4a38, {0x96, 0xfb, 0x7a, 0xde, 0xd0, 0x80, 0x51, 0x6a}};
static void *parent, *device;
static struct services *bs;
static struct ticket local;
static u8 source[PATH_CAP], child_path[PATH_CAP + 64];
static const u16 filename[] = u"\\EFI\\BOOT\\BOOTX64.EFI";
static u8 bank[FILE_BYTES + 1];

struct file {
    u64 revision;
    u64 (*open)(struct file *, struct file **, const u16 *, u64, u64);
    u64 (*close)(struct file *);
    void *remove;
    u64 (*read)(struct file *, u64 *, void *);
};
struct volume {
    u64 revision;
    u64 (*open)(struct volume *, struct file **);
};
OFFSET(file, read, 32);
void sha256(const u8 *, u32, u8 *);

static int source_path(void) {
    const struct loaded *loader = interface(bs, parent, &loaded_id);
    if (!loader || !loader->device) return 0;
    device = loader->device;
    const u8 *p = interface(bs, device, &path_id);
    for (u32 i = 0; p && i <= PATH_CAP - 4;) {
        u32 n = word(p + i + 2);
        if (n < 4 || n > PATH_CAP - i) return 0;
        if (p[i] == 127) {
            if (!i || !path_end(p + i)) return 0;
            copy(source, p, i + 4);
            copy(child_path, p, i);
            put(child_path + i, 0x0404);
            put(child_path + i + 2, sizeof(filename) + 4);
            copy(child_path + i + 4, (const u8 *)filename, sizeof(filename));
            store32(child_path + i + 4 + sizeof(filename), 0x0004ff7f);
            return 1;
        }
        i += n;
    }
    return 0;
}

/* The whole signed slot file is an input to this particular VM build.
 * Read it once before offering N and again on the final key. Even a valid
 * update for either slot makes the normal selector the only option. */
static int bank_matches(void) {
    struct volume *v = interface(bs, device, &fs_id);
    struct file *root = 0, *f = 0;
    if (!v || !v->open || v->open(v, &root) || !root || !root->close) return 0;
    u64 status = root->open ? root->open(root, &f, u"\\POSBOOT.UPD", 1, 0) : UNSUPPORTED;
    u64 closed = root->close(root);
    if (status || !f || !f->close) return 0;
    int ok = !closed && f->read;
#ifdef ACTIVE_NOTE
    /* Check each exact read on the same read-only file. While editing,
     * give the shared keyboard time between chunks, including the EOF
     * check on the final chunk. No input on the boot and power paths. */
    for (u32 at = 0; ok && at < FILE_BYTES; at += 65536) {
        u64 n = 65536 + (at + 65536 == FILE_BYTES);
        if (keys) keys(1);
        ok = !f->read(f, &n, bank + at) && n == 65536;
        if (keys) keys(0);
    }
#else
    u64 n = sizeof(bank);
    ok = ok && !f->read(f, &n, bank) && n == FILE_BYTES;
#endif
    if (f->close(f) || !ok || !same(bank, bank + FILE_BYTES - 512, 512) ||
        !empty(bank + 512, 512) || !envelope(bank + 1024, 1) || number(bank + 1032) != 2 ||
        number(bank + 1044) != KEEP_BOOT)
        return 0;
    u8 hash[32];
    sha256(bank, FILE_BYTES, hash);
    if (!same(hash, expected_bank, 32)) return 0;
    sha256(bank, 512, local.binding);
    return !empty(local.binding, 32);
}

static void card(u32 x, u32 y, u32 w, const char *key, const char *name, const char *first,
                 const char *second, u32 color) {
    frame(x, y, w, 118, EDGE, PANEL);
    frame(x + 15, y + 15, 52, 24, color, FOCUS);
    label(x + 23, y + 24, color, key);
    text(&s, x + 15, y + 51, 2, WHITE, name);
    label(x + 15, y + 80, WHITE, first);
    label(x + 15, y + 96, SOFT, second);
}
static int prompt(const struct display *d, u32 seconds) {
    u32 w = d->w, h = d->h, y = h / 2 - 48, side = (w - 48) / 2;
    rect(0, 0, w, h, BG);
    logo(14, 7);
    text(&s, 57, 12, 2, WHITE, "POSITRON");
    rect(169, 9, 1, 20, EDGE);
    label(184, 16, CYAN, "LOCAL BOOT");
    label(w - 96, 16, SOFT, "QEMU / USB");
    rect(16, 37, w - 32, 1, EDGE);
    text(&s, 16, y - 46, 2, WHITE, "Choose a session");
    label(16, y - 22, SOFT, "Use the keyboard to start.");
    card(16, y, side, "N", "Notebook", "Open POSNOTE.BIN on this USB.",
         "Saving requires a separate choice.", CYAN);
    card(w - 16 - side, y, side, "Enter", "Usual startup", "Continue to the development menu.",
         "The signed selector stays available.", GREEN);
    char count[] = "Usual startup in 5 s";
    count[17] = '0' + seconds;
    label(16, h - 32, WHITE, count);
    rect(16, h - 15, w - 32, 2, EDGE);
    rect(16, h - 15, (w - 32) * seconds / 5, 2, GREEN);
    return present(d, seconds == 5);
}
static int selected(struct system *sys) {
    if (!sys->in || !sys->in->read || !bs->stall ||
        !boot_partition(&local, source, sizeof(source)) || !fixture_device(&local))
        return 0;
    struct display d;
    if (!display_mode(&d, interface(bs, 0, &graphics_id)) || !bank_matches()) return 0;
    u32 mode = d.gop->mode->current;
    for (u32 sec = 5; sec; --sec) {
        if (!prompt(&d, sec)) return 0;
        for (u32 i = 0; i < 20; ++i) {
            struct key k;
            if (!sys->in->read(sys->in, &k)) {
                if (k.scan == 23 || (!k.scan && k.code == '\r')) return 0;
                if (!k.scan && (k.code == 'n' || k.code == 'N')) {
                    struct display current;
                    return display_mode(&current, d.gop) && d.gop->mode->current == mode &&
                           current.width == d.width && current.height == d.height && bank_matches();
                }
            }
            if (bs->stall(50000)) return 0;
        }
    }
    return 0;
}

static void launch(const u8 *data, u32 size, struct ticket *choice) {
    void *handle = 0;
    if (!bs->load(0, parent, child_path, (void *)data, size, &handle) && handle) {
        struct loaded *child = interface(bs, handle, &loaded_id);
        if (child && child->device == device && child->parent == parent) {
            if (choice) {
#ifdef ACTIVE_NOTE
                attach(child, choice);
#else
                child->options = choice;
                child->options_size = sizeof(*choice);
#endif
            }
            bs->start(handle, 0, 0);
            return;
        }
    }
    if (handle) bs->unload(handle);
}

u64 local_main(void *image, struct system *sys) {
    if (!image || !sys || sys->header.signature != 0x5453595320494249ULL ||
        sys->header.size < sizeof(*sys) || !sys->bs ||
        sys->bs->header.signature != 0x56524553544f4f42ULL ||
        sys->bs->header.size < sizeof(*sys->bs))
        return UNSUPPORTED;
    parent = image;
    bs = sys->bs;
    if (bs->handle && bs->load && bs->start && bs->unload && source_path()) {
        local.magic = LOCAL_MAGIC;
        local.slot = ~0u;
        local.boot = NO_BOOT;
        if (allowed(&local) && selected(sys)) launch(notebook_image, notebook_image_bytes, &local);
        launch(startup_image, startup_image_bytes, 0);
    }
    if (sys->out && sys->out->show)
        sys->out->show(sys->out,
                       u"POSITRON   Could not continue startup. Check the simulated USB.\r\n");
    for (;;)
        __asm__ volatile("hlt");
}
