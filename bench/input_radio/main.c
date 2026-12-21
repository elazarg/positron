/* Remain in Boot Services. The child runs the complete control workspace
 * from a byte-identical image on the same volume as the pinned MOUSE.DRV. */
#include "radio.h"
struct services *services;
static u32 code;
static void *boundary[5];
static int provisioned;
static void power(int);
static void poll(pull_fn, u8 *);
static const char off[] = "BT OFF    B START   A ALT";
struct companion observer = {.power = power, .poll = poll, .label = off};
void phase(const char *what, u32 detail) {
    static char text[36];
    if (observer.active || !observer.repaint) return;
    copy((u8 *)text, (const u8 *)"BT ", 3);
    unsigned n = 3;
    while (n < 24 && *what) text[n++] = *what++;
    text[n++] = ' ';
    for (int i = 7; i >= 0; --i) text[n++] = "0123456789ABCDEF"[(detail >> (i * 4)) & 15];
    text[n] = 0;
    observer.label = text;
    observer.repaint();
}
static char error[] = "BT ERROR 00000000  B RETRY";

/* The original loader never returns from stop(). Only synchronous
 * foreground calls enter this boundary. Interrupt callbacks only enqueue.
 * A failed radio operation ends this link and returns to the local lab. */
_Noreturn void stop(u32 reason) {
    code = reason;
    __builtin_longjmp(boundary, 1);
}
static int attempt(void (*operation)(void)) {
    if (__builtin_setjmp(boundary)) return 0;
    operation();
    return 1;
}
static void close_link(const char *label) {
    observer.active = 0;
    phase("STOP RADIO", code);
    end_link();
    if (present() && !attempt(stop_radio)) label = "BT STOP UNCONFIRMED   B RETRY";
    end_link();
    phase("RELEASE", code);
    observer.label = release() ? label : "BT RELEASE FAILED    B RETRY";
}
static void failed(void) {
    for (int i = 0; i < 8; ++i) error[16 - i] = "0123456789ABCDEF"[(code >> (4 * i)) & 15];
    close_link(error);
}
static int has_random(void) {
    u32 a = 1, b, c, d;
    __asm__ volatile("cpuid" : "+a"(a), "=b"(b), "=c"(c), "=d"(d));
    return (c >> 30) & 1;
}
static void power(int on) {
    if (!on) {
        close_link(off);
        return;
    }
    code = 0;
    phase("CHECK CLOCK", on);
    if (!provisioned) {
        observer.label = "BT NEEDS TRACE.KEY";
        return;
    }
    if (!has_random() || !(ticks_per_ms = calibrate_clock(services->stall))) {
        observer.label = "BT NO RANDOM OR CLOCK";
        return;
    }
    phase("CHECK USB", on);
    if (!release()) {
        observer.label = "BT RELEASE FAILED    B RETRY";
        return;
    }
    const char *issue = attach(on);
    if (issue) {
        close_link(issue);
        return;
    }
    if (!attempt(start_radio)) {
        failed();
        return;
    }
    observer.active = 1;
}
static void poll(pull_fn pull, u8 *action) {
    fetch_frame = pull;
    pending = action;
    if (!attempt(service_radio)) {
        action[0] = 0;
        failed();
    }
    fetch_frame = 0;
    pending = 0;
}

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
u32 radio_file(void *device, const u16 *name, u8 *buffer, u32 capacity) {
    static const struct guid fs_id = {
        0x964e5b22, 0x6459, 0x11d2, {0x8e, 0x39, 0, 0xa0, 0xc9, 0x69, 0x72, 0x3b}};
    struct volume *v = interface(services, device, &fs_id);
    struct file *dir = 0, *f = 0;
    if (!v || !v->open || v->open(v, &dir) || !dir || !dir->close) return 0;
    u64 status = dir->open ? dir->open(dir, &f, name, 1, 0) : UNSUPPORTED;
    dir->close(dir);
    if (status || !f || !f->close) return 0;
    u64 n = capacity;
    int ok = f->read && !f->read(f, &n, buffer) && n <= capacity;
    return !f->close(f) && ok ? n : 0;
}
static int get_key(void *device) {
    if (radio_file(device, u"\\EFI\\BOOT\\TRACE.KEY", root_key, sizeof(root_key)) != 16) return 0;
    for (int i = 0; i < 16; ++i)
        if (root_key[i]) return 1;
    return 0;
}

extern const u8 workspace[];
extern const u32 length;
u64 efi_main(void *image, struct system *s) {
    static const struct guid path_id = {
        0x09576e91, 0x6d3f, 0x11d2, {0x8e, 0x39, 0, 0xa0, 0xc9, 0x69, 0x72, 0x3b}};
    if (!image || !s || s->header.signature != 0x5453595320494249ULL ||
        s->header.size < sizeof(*s) || !s->bs || s->bs->header.signature != 0x56524553544f4f42ULL ||
        s->bs->header.size < sizeof(*services))
        return UNSUPPORTED;
    services = s->bs;
    typedef u64 (*remove_fn)(void *, const struct guid *, void *);
    remove_fn remove = (remove_fn)services->other_handle[1];
    struct loaded *app = interface(services, image, &loaded_id);
    if (!app || !app->device || !services->load || !services->start) return UNSUPPORTED;
    if (development) {
        if (!development->prepare(app)) return UNSUPPORTED;
        observer.development = 1;
    }
    u8 *path = interface(services, app->device, &path_id);
    void *child = 0;
    if (!path || services->load(0, image, path, (void *)workspace, length, &child) || !child)
        return UNSUPPORTED;
    struct loaded *lab = interface(services, child, &loaded_id);
    if (!lab || lab->device != app->device || lab->parent != image) {
        if (services->unload) services->unload(child);
        return UNSUPPORTED;
    }
    int installed =
        services->install && remove && !services->install(&image, &companion_id, 0, &observer);
    if (installed) {
        provisioned = get_key(app->device);
        if (provisioned) usb_install(image);
    }
    u64 result = services->start(child, 0, 0);
    if (installed) {
        observer.repaint = 0;
        if (observer.active) power(0);
        if (!release() || !usb_uninstall() || remove(image, &companion_id, &observer)) {
            if (s->out && s->out->show)
                s->out->show(s->out, u"Radio release failed. Restart the PC.\r\n");
            for (;;) services->stall(100000);
        }
        for (int i = 0; i < 17; ++i) ((volatile u8 *)root_key)[i] = 0;
    }
    return result;
}
