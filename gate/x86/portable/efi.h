/* UEFI x64 protocol prefixes used while firmware still owns the devices.
 * File reads for optional drivers are confined to the loaded volume. */
#ifndef POSITRON_PORTABLE_EFI_H
#define POSITRON_PORTABLE_EFI_H
#include "../boot.h"

struct guid {
    u32 a;
    u16 b, c;
    u8 d[8];
};
struct header {
    u64 signature;
    u32 revision, size, crc, reserved;
};
struct key {
    u16 scan, code;
};
struct input {
    void *reset;
    u64 (*read)(struct input *, struct key *);
    void *wait;
};
struct output {
    void *reset;
    u64 (*show)(struct output *, const u16 *);
    void *test, *query, *mode, *attribute;
    u64 (*clear)(struct output *);
    u64 (*position)(struct output *, u64, u64);
    u64 (*cursor)(struct output *, u8);
};
struct binding {
    u64 (*supported)(struct binding *, void *, void *);
    u64 (*start)(struct binding *, void *, void *);
    u64 (*stop)(struct binding *, void *, u64, void **);
    u32 version;
    void *image, *handle;
};
struct services {
    struct header header;
    void *prior[4];
    u64 (*memory)(u64 *, void *, u64 *, u64 *, u32 *);
    void *pool[2];
    u64 (*event)(u32, u64, void (*)(void *, void *), void *, void **);
    u64 (*set_timer)(void *, u32, u64);
    u64 (*wait)(u64, void **, u64 *);
    void *signal;
    u64 (*close)(void *);
    void *check;
    u64 (*install)(void **, const struct guid *, u32, void *);
    void *other_handle[2];
    u64 (*handle)(void *, const struct guid *, void **);
    void *reserved;
    u64 (*notify)(const struct guid *, void *, void **);
    u64 (*locate)(u32, const struct guid *, void *, u64 *, void **);
    void *path, *configuration;
    u64 (*load)(u8, void *, const u8 *, void *, u64, void **);
    u64 (*start)(void *, u64 *, u16 **);
    void *exit;
    u64 (*unload)(void *);
    void *leave, *count;
    u64 (*stall)(u64);
    u64 (*watchdog)(u64, u64, u64, u16 *);
    u64 (*connect)(void *, void **, void *, u8);
    u64 (*disconnect)(void *, void *, void *);
    u64 (*open)(void *, const struct guid *, void **, void *, void *, u32);
    u64 (*release)(void *, const struct guid *, void *, void *);
    void *maintenance[3];
    u64 (*protocol)(const struct guid *, void *, void **);
};
struct system {
    struct header header;
    u16 *vendor;
    u32 revision;
    void *in_handle;
    struct input *in;
    void *out_handle;
    struct output *out;
    void *error_handle, *error, *runtime;
    struct services *bs;
};
struct mode_info {
    u32 version, width, height, format, masks[4], stride;
};
struct graphics_mode {
    u32 count, current;
    const struct mode_info *info;
    u64 info_size, base, bytes;
};
struct graphics {
    void *query, *set;
    u64 (*blt)(struct graphics *, u32 *, u32, u64, u64, u64, u64, u64, u64, u64);
    const struct graphics_mode *mode;
};
struct pci {
    void *access[6];
    u64 (*read)(struct pci *, u32, u32, u64, void *);
    void *other[7];
    u64 (*location)(struct pci *, u64 *, u64 *, u64 *, u64 *);
};
typedef u64 (*interrupt_fn)(void *, u64, void *, u32);
struct usb {
    u64 (*control)(struct usb *, u8 *, u32, u32, void *, u64, u32 *);
    void *bulk;
    u64 (*interrupt)(struct usb *, u8, u8, u64, u64, interrupt_fn, void *);
    void *transfer[3];
    u64 (*descriptor)(struct usb *, u8 *);
    void *config;
    u64 (*interface)(struct usb *, u8 *);
    u64 (*endpoint)(struct usb *, u8, u8 *);
};
struct relative {
    int x, y, z;
    u8 left, right;
};
struct absolute {
    u64 x, y, z;
    u32 buttons;
};
struct extent {
    u64 x, y, z, end_x, end_y, end_z;
};
struct pointer {
    void *reset;
    u64 (*read)(struct pointer *, void *);
    void *wait;
    struct extent *range; /* Used only with Absolute Pointer. */
};

#define OFFSET(t, f, v) _Static_assert(__builtin_offsetof(struct t, f) == v, #t "." #f)
OFFSET(system, bs, 96);
OFFSET(services, memory, 56);
OFFSET(services, event, 80);
OFFSET(services, wait, 96);
OFFSET(services, close, 112);
OFFSET(services, install, 128);
OFFSET(services, handle, 152);
OFFSET(services, notify, 168);
OFFSET(services, locate, 176);
OFFSET(services, load, 200);
OFFSET(services, start, 208);
OFFSET(services, unload, 224);
OFFSET(services, stall, 248);
OFFSET(services, disconnect, 272);
OFFSET(services, watchdog, 256);
OFFSET(services, connect, 264);
OFFSET(binding, handle, 40);
OFFSET(services, open, 280);
OFFSET(services, release, 288);
OFFSET(services, protocol, 320);
OFFSET(output, clear, 48);
OFFSET(graphics_mode, base, 24);
OFFSET(pci, read, 48);
OFFSET(pci, location, 112);
OFFSET(usb, descriptor, 48);
OFFSET(usb, interface, 64);
OFFSET(usb, endpoint, 72);
OFFSET(pointer, range, 24);
#define UNSUPPORTED 0x8000000000000003ULL
#endif
