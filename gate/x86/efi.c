/* x64 EFI application. Only the loader uses the UEFI 2.10 interfaces
 * (§4 tables, §7 boot services, §9 loaded image and §12.9 graphics).
 * The compiler target supplies the Microsoft x64 calling convention. */
#include "boot.h"
#ifdef BLE_BOOT
#include "ble/seed.h"
u64 ticks_per_ms;
u32 drawing[2 * 8192 + 1], drawing_size;
#endif

#define EFI_INVALID_PARAMETER 0x8000000000000002ULL
#define EFI_UNSUPPORTED       0x8000000000000003ULL
#define EFI_CONVENTIONAL_MEMORY 7
#define IDENTITY_LIMIT (1ULL << 47)

struct guid {
    u32 a;
    u16 b, c;
    u8 d[8];
};

static const struct guid loaded_image_id = {
    0x5b1b31a1, 0x9562, 0x11d2, {0x8e, 0x3f, 0x00, 0xa0, 0xc9, 0x69, 0x72, 0x3b}
};
static const struct guid graphics_id = {
    0x9042a9de, 0x23dc, 0x4a38, {0x96, 0xfb, 0x7a, 0xde, 0xd0, 0x80, 0x51, 0x6a}
};

/* Prefixes only. Keep unused functions inaccessible to the gate. */
struct table_header {
    u64 signature;
    u32 revision, size, crc, reserved;
};

struct boot_services {
    struct table_header header;
    void *tpl_and_pages[4];
    u64 (*get_memory_map)(u64 *, void *, u64 *, u64 *, u32 *);
    void *pools_events_protocols[11];
    u64 (*handle_protocol)(void *, const struct guid *, void **);
    void *protocols_and_images[9];
    u64 (*exit_boot_services)(void *, u64);
    void *counter;
    u64 (*stall)(u64);
    u64 (*set_watchdog_timer)(u64, u64, u64, u16 *);
    void *controllers_and_protocols[7];
    u64 (*locate_protocol)(const struct guid *, void *, void **);
};

struct text_output {
    void *reset;
    u64 (*output_string)(struct text_output *, const u16 *);
};

struct system_table {
    struct table_header header;
    u16 *vendor;
    u32 revision;
    void *input_handle, *input, *output_handle;
    struct text_output *output;
    void *error_handle, *error, *runtime;
    struct boot_services *services;
};

struct loaded_image {
    u32 revision;
    void *parent, *system, *device, *path, *reserved;
    u32 options_size;
    void *options;
    void *base;
    u64 size;
};

struct mode_info {
    u32 version, width, height, format, masks[4], stride;
};

struct graphics_mode {
    u32 count, current;
    const struct mode_info *info;
    u64 info_size, base, size;
};

struct graphics {
    void *query, *set, *blt;
    const struct graphics_mode *mode;
};

struct memory_descriptor {
    u32 type, padding;
    u64 physical, virtual_address, pages, attributes;
};

#define OFFSET(tag, field, value) \
    _Static_assert(__builtin_offsetof(struct tag, field) == value, #tag "." #field)
OFFSET(system_table, output, 64);
OFFSET(system_table, services, 96);
OFFSET(boot_services, get_memory_map, 56);
OFFSET(boot_services, handle_protocol, 152);
OFFSET(boot_services, exit_boot_services, 232);
OFFSET(boot_services, stall, 248);
OFFSET(boot_services, set_watchdog_timer, 256);
OFFSET(boot_services, locate_protocol, 320);
OFFSET(loaded_image, base, 64);
OFFSET(graphics_mode, base, 24);
OFFSET(memory_descriptor, pages, 24);

static struct boot_info boot;
_Alignas(8) static u8 memory_map[256 * 1024];

#if defined(OPERATOR_LINK) || defined(BLE_BOOT)
/* Optional local radio inputs from the volume that loaded this image.
 * UEFI Simple File System and EFI_FILE_PROTOCOL, read only. */
struct file {
    u64 revision;
    u64 (*open)(struct file *, struct file **, const u16 *, u64, u64);
    u64 (*close)(struct file *);
    void *remove;
    u64 (*read)(struct file *, u64 *, void *);
};
struct volume {
    u64 revision;
    u64 (*open_volume)(struct volume *, struct file **);
};
OFFSET(loaded_image, device, 24);
OFFSET(file, read, 32);

#ifdef BLE_BOOT
extern u8 sfi[3][832 * 1024], ddc[3][1024];
extern u32 sfi_size[3], ddc_size[3];
static u32 read_local(struct file *root, const u16 *path, u8 *dest, u64 cap) {
    struct file *file = 0;
    if (root->open(root, &file, path, 1, 0) || !file) return 0;
    u64 n = cap, err = file->read(file, &n, dest);
    file->close(file);
    return !err && n < cap ? n : 0;
}
#else
static u32 read_radio(struct file *root, const u16 *path, int pnvm) {
    static u8 ucode[1752652+1], board[55096+1];
    struct file *file = 0;
    if (root->open(root, &file, path, 1, 0) || !file) return 0;
    u8 *buffer = pnvm ? board : ucode;
    u64 capacity = pnvm ? sizeof(board) : sizeof(ucode), size = capacity;
    u64 error = file->read(file, &size, buffer);
    file->close(file);
    return !error && size < capacity && radio_parse(buffer, (u32)size, pnvm) ? 2 : 1;
}

#endif

static void radio_files(struct boot_services *bs, void *device) {
    static const struct guid fs = {
        0x964e5b22, 0x6459, 0x11d2, {0x8e,0x39,0x00,0xa0,0xc9,0x69,0x72,0x3b}
    };
    void *protocol = 0;
    if (!device || bs->handle_protocol(device, &fs, &protocol) || !protocol) return;
    struct volume *volume = protocol;
    struct file *root = 0;
    if (volume->open_volume(volume, &root) || !root) return;
#ifdef BLE_BOOT
    drawing_size = read_local(root, u"\\EFI\\POSITRON\\START.PIX", (u8 *)drawing, sizeof(drawing));
    if (read_local(root, u"\\EFI\\POSITRON\\AUDIO.KEY", audio_root, sizeof(audio_root)) == 16)
        for (u32 i = 1; i < 16; i++) audio_enabled |= audio_root[i] ^ audio_root[0];
    sfi_size[0] = read_local(root, u"\\EFI\\POSITRON\\BT0.SFI", sfi[0], sizeof(sfi[0]));
    sfi_size[1] = read_local(root, u"\\EFI\\POSITRON\\BT16.SFI", sfi[1], sizeof(sfi[1]));
    sfi_size[2] = read_local(root, u"\\EFI\\POSITRON\\BTAX.SFI", sfi[2], sizeof(sfi[2]));
    ddc_size[2] = read_local(root, u"\\EFI\\POSITRON\\BTAX.DDC", ddc[2], sizeof(ddc[2]));
    ddc_size[0] = read_local(root, u"\\EFI\\POSITRON\\BT0.DDC", ddc[0], sizeof(ddc[0]));
    ddc_size[1] = read_local(root, u"\\EFI\\POSITRON\\BT16.DDC", ddc[1], sizeof(ddc[1]));
#else
    boot.firmware = read_radio(root, u"\\EFI\\POSITRON\\WIFI.UC", 0);
    boot.pnvm = read_radio(root, u"\\EFI\\POSITRON\\WIFI.PNV", 1);
#endif
    root->close(root);
}
#endif

static u64 reject(struct system_table *system, const u16 *message) {
    if (system->output && system->output->output_string)
        system->output->output_string(system->output, message);
    return EFI_UNSUPPORTED;
}

static int framebuffer(const struct graphics *gop) {
    const struct graphics_mode *mode = gop ? gop->mode : 0;
    if (!mode || mode->current >= mode->count || !mode->info ||
        mode->info_size < sizeof(struct mode_info) || !mode->base ||
        mode->base >= IDENTITY_LIMIT || (mode->base & 3))
        return 0;
    const struct mode_info *info = mode->info;
    if (info->width < 640 || info->height < 480 || info->stride < info->width ||
        info->format > 1)
        return 0;
    u64 pixels = (u64)info->stride * info->height;
    if (pixels > 0xffffffff || pixels > mode->size / 4 ||
        mode->base + pixels * 4 > IDENTITY_LIMIT)
        return 0;
    if (mode->base < boot.image_base + boot.image_size &&
        boot.image_base < mode->base + pixels * 4)
        return 0;
    boot.framebuffer = mode->base;
    boot.width = info->width;
    boot.height = info->height;
    boot.stride = info->stride;
    boot.format = info->format;
    return 1;
}

static int read_map(struct boot_services *bs, u64 *key) {
    u64 size = sizeof(memory_map), step = 0;
    u32 version = 0;
    if (bs->get_memory_map(&size, memory_map, key, &step, &version) ||
        version != 1 || !size || size > sizeof(memory_map) ||
        step < sizeof(struct memory_descriptor) || step % 8 || size % step)
        return 0;
    /* The firmware chooses the stride. It can exceed the known prefix. */
    u64 pages = 0;
    for (u64 at = 0; at < size; at += step) {
        const struct memory_descriptor *entry = (const void *)(memory_map + at);
        if (entry->type == EFI_CONVENTIONAL_MEMORY) {
            if (entry->pages > (~0ULL >> 12) - pages)
                return 0;
            pages += entry->pages;
        }
    }
    boot.conventional_pages = pages;
    boot.descriptors = (u32)(size / step);
    return 1;
}

/* After the first ExitBootServices attempt even the text console may be
 * gone. Leave a red band across the screen without calling firmware. */
static _Noreturn void failed_exit(void) {
    __asm__ volatile("cli; cld" ::: "memory");
    volatile u32 *screen = (volatile u32 *)boot.framebuffer;
    for (u32 y = 0; y < 32; ++y)
        for (u32 x = 0; x < boot.width; ++x)
            screen[y * boot.stride + x] = boot.format ? 0xff0000 : 0xff;
    for (;;)
        __asm__ volatile("hlt");
}

u64 efi_main(void *image, struct system_table *system) {
    if (!image || !system || system->header.signature != 0x5453595320494249ULL ||
        system->header.size < sizeof(*system))
        return EFI_INVALID_PARAMETER;
    struct boot_services *bs = system->services;
    if (!bs || bs->header.signature != 0x56524553544f4f42ULL ||
        bs->header.size < sizeof(*bs) || !bs->handle_protocol || !bs->locate_protocol ||
        !bs->set_watchdog_timer || !bs->get_memory_map || !bs->exit_boot_services)
        return reject(system, u"POSITRON: incomplete EFI services\r\n");

    u64 cr4;
    __asm__ volatile("mov %%cr4, %0" : "=r"(cr4));
    if (cr4 & (1ULL << 12))
        return reject(system, u"POSITRON: five-level paging unsupported\r\n");

    void *protocol = 0;
    if (bs->handle_protocol(image, &loaded_image_id, &protocol) || !protocol)
        return reject(system, u"POSITRON: loaded image unavailable\r\n");
    const struct loaded_image *loaded = protocol;
    boot.image_base = (u64)loaded->base;
    boot.image_size = loaded->size;
    if (!boot.image_base || !boot.image_size || boot.image_base >= IDENTITY_LIMIT ||
        boot.image_size > IDENTITY_LIMIT - boot.image_base)
        return reject(system, u"POSITRON: invalid image bounds\r\n");

    /* Prefer the active console. Some platforms expose only a text
     * splitter on that handle and publish graphics separately. */
    protocol = 0;
    if (!system->output_handle ||
        bs->handle_protocol(system->output_handle, &graphics_id, &protocol) ||
        !framebuffer(protocol)) {
        protocol = 0;
        if (bs->locate_protocol(&graphics_id, 0, &protocol) || !framebuffer(protocol))
            return reject(system, u"POSITRON: need a 640x480 or larger RGB/BGR framebuffer\r\n");
    }
    if (bs->set_watchdog_timer(0, 0x10000, 0, 0))
        return reject(system, u"POSITRON: could not disable EFI watchdog\r\n");

#if defined(OPERATOR_LINK) || defined(BLE_BOOT)
    radio_files(bs, loaded->device);
#endif
#ifdef BLE_BOOT
    ticks_per_ms = calibrate_clock(bs->stall);
#endif
#ifdef OPERATOR_LINK
    /* Check only for installed interfaces. Do not scan, associate, retain
     * the interfaces after handoff or assume they cover the onboard NIC. */
    static const struct guid wifi[] = {
        {0x0da55bc9, 0x45f8, 0x4bb4, {0x87,0x19,0x52,0x24,0xf1,0x8a,0x4d,0x45}},
        {0x1b0fb9bf, 0x699d, 0x4fdd, {0xa7,0xc3,0x25,0x46,0x68,0x1b,0xf6,0x3b}}
    };
    for (unsigned i = 0; i < 2; ++i) {
        protocol = 0;
        if (!bs->locate_protocol(&wifi[i], 0, &protocol) && protocol)
            boot.wifi = i+1;
    }
#endif

    for (unsigned attempt = 0; attempt < 4; ++attempt) {
        u64 key;
        if (!read_map(bs, &key)) {
            if (!attempt)
                return reject(system, u"POSITRON: invalid or oversized EFI memory map\r\n");
            failed_exit();
        }
        u64 status = bs->exit_boot_services(image, key);
        if (!status) {
            __asm__ volatile("cli; cld" ::: "memory");
            gate_main(&boot);
        }
        if (status != EFI_INVALID_PARAMETER)
            break;
    }
    failed_exit();
}
