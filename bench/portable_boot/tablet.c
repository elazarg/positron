/* Test-only USB adapter for the fixed Bochs 2.8 rig. No hotplug. Leave
 * the tablet in report protocol and pass its samples through the same
 * absolute input path as a firmware pointer. Never shipped in the kit. */
#include "main.c"

static struct input *keyboard_input;
static struct absolute queue[16];
static unsigned head, tail, failed;

static u64 packet(void *data, u64 length, void *context, u32 error) {
    (void)context;
    /* OVMF on this UHCI controller also calls back on empty polls. */
    if (!length && !error) return 0;
    const u8 *p = data;
    unsigned i = __atomic_load_n(&tail, __ATOMIC_RELAXED), next = (i + 1) % 16;
    if (error || length != 6 || !p || p[2] > 127 || p[4] > 127 ||
        next == __atomic_load_n(&head, __ATOMIC_ACQUIRE)) {
        __atomic_store_n(&failed, 1, __ATOMIC_RELEASE);
        return 0;
    }
    queue[i] = (struct absolute){p[1] | (u32)p[2] << 8, p[3] | (u32)p[4] << 8, 0, p[0] & 1};
    __atomic_store_n(&tail, next, __ATOMIC_RELEASE);
    return 0;
}

static u64 read_tablet(struct pointer *device, void *out) {
    (void)device;
    unsigned i = __atomic_load_n(&head, __ATOMIC_RELAXED);
    if (__atomic_load_n(&failed, __ATOMIC_ACQUIRE) || i == __atomic_load_n(&tail, __ATOMIC_ACQUIRE))
        return UNSUPPORTED;
    *(struct absolute *)out = queue[i];
    __atomic_store_n(&head, (i + 1) % 16, __ATOMIC_RELEASE);
    return 0;
}

static u64 next_key(struct input *in, struct key *key) {
    (void)in;
    static struct extent range = {.end_x = 32767, .end_y = 32767};
    static struct pointer pad = {.read = read_tablet, .range = &range};
    machine.absolute = &pad;
    return keyboard_input->read(keyboard_input, key);
}

static int tablet(struct usb *u) {
    u8 f[9], ep[7];
    return u && u->interface && u->endpoint && u->interrupt &&
           !u->interface(u, f) && !f[3] && f[4] == 1 && f[5] == 3 && f[6] == 1 && f[7] == 2 &&
           !u->endpoint(u, 0, ep) && ep[2] == 0x81 && ep[3] == 3 && ep[4] == 6 && !ep[5];
}

u64 fixture_main(void *image, struct system *system) {
    if (!system || !system->in || !system->in->read || !system->bs) return UNSUPPORTED;
    struct services *bs = system->bs;
    void *list[8], *device = 0, *usb = 0;
    unsigned partial = 0, count = handles(bs, &usb_id, list, 8, &partial);
    for (unsigned i = 0; i < count; ++i) {
        if (!tablet(interface(bs, list[i], &usb_id))) continue;
        if (device) return UNSUPPORTED;
        device = list[i];
    }
    if (!device || partial || !bs->open || !bs->release ||
        bs->open(device, &usb_id, &usb, image, device, 0x10)) return UNSUPPORTED;
    struct usb *u = usb;
    u64 status = UNSUPPORTED;
    if (tablet(u) && !u->interrupt(u, 0x81, 1, 8, 6, packet, 0)) {
        keyboard_input = system->in;
        struct input input = {.read = next_key};
        struct system local;
        __builtin_memcpy_inline(&local, system, sizeof(local));
        local.in = &input;
        status = efi_main(image, &local);
        u->interrupt(u, 0x81, 0, 0, 0, 0, 0);
    }
    bs->release(device, &usb_id, image, device);
    return status;
}
