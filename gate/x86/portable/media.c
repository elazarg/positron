/* Read a fixed file from the parent's volume. Never search other volumes
 * or ask firmware to locate a replacement if the file is unavailable. */
#include "driver.h"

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
static const struct guid fs_id = {
    0x964e5b22, 0x6459, 0x11d2, {0x8e, 0x39, 0, 0xa0, 0xc9, 0x69, 0x72, 0x3b}};
static const struct guid path_id = {
    0x09576e91, 0x6d3f, 0x11d2, {0x8e, 0x39, 0, 0xa0, 0xc9, 0x69, 0x72, 0x3b}};
static const u16 mouse_name[] = u"\\EFI\\BOOT\\MOUSE.DRV", pack_name[] = u"\\EFI\\BOOT\\NATIVE.DRV";
static u8 buffer[65536 + 1], path[1024];
void sha256(const u8 *, u32, u8 *);

static unsigned read_image(struct volume *v, const u16 *name, const struct fingerprint *pin) {
    struct file *root = 0, *f = 0;
    if (!v || !v->open || v->open(v, &root) || !root || !root->close) return REFUSED;
    u64 status = root->open ? root->open(root, &f, name, 1, 0) : UNSUPPORTED;
    root->close(root);
    if (status == 0x800000000000000eULL) return ABSENT;
    if (status || !f || !f->close) return REFUSED;
    u64 n = pin->size + 1;
    int ok = f->read && !f->read(f, &n, buffer);
    if (f->close(f) || !ok) return REFUSED;
    if (n != pin->size) return DAMAGED;
    u8 hash[32];
    sha256(buffer, pin->size, hash);
    for (unsigned i = 0; i < sizeof(hash); ++i)
        if (pin->digest[i] != hash[i]) return DAMAGED;
    return PRESENT;
}

static int image_path(const u8 *p, const u16 *name, unsigned bytes) {
    unsigned end = sizeof(path) - bytes - 8;
    for (unsigned i = 0; p && i <= end;) {
        unsigned n = p[i + 2] + 256 * p[i + 3];
        if (n < 4 || n > sizeof(path) - i) return 0;
        if (p[i] == 127) {
            if (!i || p[i + 1] != 255 || n != 4) return 0;
            path[i++] = 4; /* Media Device Path / File Path */
            path[i++] = 4;
            path[i++] = bytes + 4;
            path[i++] = 0;
            for (unsigned j = 0; j < bytes; ++j)
                path[i++] = ((const u8 *)name)[j];
            path[i++] = 127;
            path[i++] = 255;
            path[i++] = 4;
            path[i] = 0;
            return 1;
        }
        for (unsigned j = 0; j < n; ++j, ++i)
            path[i] = p[i];
    }
    return 0;
}

unsigned run_driver(struct services *bs, void *parent, struct request *r) {
    if (!parent || (r->operation != MOUSE && r->operation != PROBE && r->operation != SWITCH))
        return REFUSED;
    int mouse = r->operation == MOUSE;
    const struct fingerprint *pin = mouse ? &mouse_pin : &pack_pin;
    if (!pin->size) return ABSENT;
    if (pin->size >= sizeof(buffer) || !bs->load || !bs->unload || !bs->start) return REFUSED;
    struct loaded *app = interface(bs, parent, &loaded_id);
    if (!app || !app->device) return REFUSED;
    void *device = app->device, *image = 0;
    const u16 *name = mouse ? mouse_name : pack_name;
    if (!image_path(interface(bs, device, &path_id), name,
                    mouse ? sizeof(mouse_name) : sizeof(pack_name)))
        return REFUSED;
    unsigned status = read_image(interface(bs, device, &fs_id), name, pin);
    if (status != PRESENT) return status;
    if (!bs->load(0, parent, path, buffer, pin->size, &image) && image) {
        struct loaded *child = interface(bs, image, &loaded_id);
        if (child && child->device == device && child->parent == parent) {
            child->options = r;
            child->options_size = sizeof(*r);
            r->abi = DRIVER_ABI;
            r->result = REFUSED;
            if (bs->start(image, 0, 0)) return REFUSED;
            return r->result;
        }
    }
    if (image) bs->unload(image);
    return REFUSED;
}
