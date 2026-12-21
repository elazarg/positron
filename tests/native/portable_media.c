/* Firmware double. Device identity must come from the parent image. */
#include <assert.h>
#include <string.h>
#include "media.c"

const struct fingerprint pack_pin = {0};
const struct fingerprint mouse_pin = {
    3, {0xba, 0x78, 0x16, 0xbf, 0x8f, 0x01, 0xcf, 0xea, 0x41, 0x41, 0x40,
        0xde, 0x5d, 0xae, 0x22, 0x23, 0xb0, 0x03, 0x61, 0xa3, 0x96, 0x17,
        0x7a, 0x9c, 0xb4, 0x10, 0xff, 0x61, 0xf2, 0x00, 0x15, 0xad}};

static int usb, other;
static struct loaded parent = {.device = &usb}, child = {.device = &usb, .parent = &parent};
static struct file root, file;
static struct volume volume;
static struct request job = {.operation = MOUSE};
static struct services bs;
static struct system sys = {.bs = &bs};
static unsigned opened, closed, loaded, started, unloaded;
static u64 open_error, read_error, load_error, start_error;
static const char *content = "abc";
static u8 source[] = {1, 1, 6, 0, 0, 20, 127, 255, 4, 0};

static u64 lookup(void *dev, const struct guid *id, void **out) {
    assert(dev);
    if (id == &loaded_id) {
        assert(dev == &parent || dev == &child);
        *out = dev;
    } else {
        assert(dev == &usb && (id == &fs_id || id == &path_id));
        *out = id == &fs_id ? (void *)&volume : (void *)source;
    }
    return 0;
}

static u64 open_volume(struct volume *v, struct file **out) {
    assert(v == &volume);
    ++opened;
    *out = &root;
    return 0;
}

static u64 open_file(struct file *f, struct file **out, const u16 *name, u64 mode, u64 attr) {
    assert(f == &root && mode == 1 && !attr);
    assert(!memcmp(name, u"\\EFI\\BOOT\\MOUSE.DRV", sizeof(mouse_name)));
    *out = &file;
    return open_error;
}

static u64 read_chunk(struct file *f, u64 *n, void *dest) {
    assert(f == &file && *n == 4 && strlen(content) <= *n);
    *n = strlen(content);
    memcpy(dest, content, *n);
    return read_error;
}

static u64 close_file(struct file *f) {
    assert(f == &root || f == &file);
    ++closed;
    return 0;
}

static u64 load(u8 boot, void *app, const u8 *p, void *data, u64 size, void **out) {
    assert(!boot && app == &parent && size == 3 && !memcmp(data, "abc", 3));
    assert(!memcmp(p, source, 6) && p[6] == 4 && p[7] == 4);
    assert(p[8] == sizeof(mouse_name) + 4 && !p[9]);
    assert(!memcmp(p + 10, mouse_name, sizeof(mouse_name)));
    assert(!memcmp(p + 10 + sizeof(mouse_name), source + 6, 4));
    ++loaded;
    *out = &child;
    return load_error;
}

static u64 start(void *image, u64 *length, u16 **text) {
    assert(image == &child && !length && !text && request(image, &sys) == &job);
    ++started;
    job.result = PRESENT;
    return start_error;
}

static u64 unload(void *image) {
    assert(image == &child);
    ++unloaded;
    return 0;
}

static unsigned run(void) { return run_driver(&bs, &parent, &job); }

int main(void) {
    bs = (struct services){.handle = lookup, .load = load, .start = start, .unload = unload};
    root = (struct file){.open = open_file, .close = close_file};
    file = (struct file){.read = read_chunk, .close = close_file};
    volume.open = open_volume;
    assert(!request(&child, &sys));
    job.operation = PROBE;
    assert(run() == ABSENT && !opened);
    job.operation = 0;
    assert(run() == REFUSED && !opened);
    job.operation = MOUSE;
    parent.device = 0;
    assert(run() == REFUSED && !opened);
    parent.device = &usb;
    source[2] = 1;
    assert(run() == REFUSED && !opened);
    source[2] = 6;
    source[7] = 1;
    assert(run() == REFUSED && !opened);
    source[7] = 255;
    open_error = 0x800000000000000eULL;
    assert(run() == ABSENT && opened == 1 && closed == 1);
    open_error = 0;
    read_error = 1;
    assert(run() == REFUSED && closed == 3);
    read_error = 0;
    content = "ab";
    assert(run() == DAMAGED);
    content = "abcd";
    assert(run() == DAMAGED);
    content = "bad";
    assert(run() == DAMAGED && closed == 9 && !loaded);
    content = "abc";
    child.device = &other;
    assert(run() == REFUSED && unloaded == 1 && !started);
    child.device = &usb;
    child.parent = &other;
    assert(run() == REFUSED && unloaded == 2 && !started);
    child.parent = &parent;
    load_error = 1;
    assert(run() == REFUSED && unloaded == 3 && !started);
    load_error = 0;
    start_error = 1;
    assert(run() == REFUSED && unloaded == 3 && started == 1);
    start_error = 0;
    assert(run() == PRESENT && loaded == 5 && started == 2 && unloaded == 3);
    job.abi = 0;
    assert(!request(&child, &sys));
}
