/* Disposable OVMF fixture. Give the unmodified MOUSE.DRV one synthetic USB
 * interface. Only its registered callback can deliver movement to the map. */
#include "main.c"

static struct input *keys;
static interrupt_fn deliver;
static int silent, halted, blocked, broken;

static u64 face(struct usb *u, u8 *data) {
    (void)u;
    const u8 mouse[] = {9, 4, 0, 0, 1, 3, 1, 2, 0};
    __builtin_memcpy_inline(data, mouse, sizeof(mouse));
    return 0;
}

static u64 endpoint(struct usb *u, u8 index, u8 *data) {
    (void)u;
    const u8 ep[] = {7, 5, 0x83, 3, 8, 0, 8};
    if (index) return UNSUPPORTED;
    __builtin_memcpy_inline(data, ep, sizeof(ep));
    return 0;
}

static u64 control(struct usb *u, u8 *q, u32 direction, u32 timeout, void *data, u64 n,
                   u32 *status) {
    (void)u;
    *status = 0;
    if (q[0] == 0xa1 && q[1] == 3 && n == 1 && !direction) {
        *(u8 *)data = 0;
        return 0;
    }
    if (!deliver && halted && q[0] == 2 && q[1] == 1 && !q[2] && !q[3] && q[4] == 0x83 && !q[5] &&
        !q[6] && !q[7] && direction == 2 && timeout && !data && !n) {
        halted = 0;
        return 0;
    }
    broken = 1;
    return UNSUPPORTED;
}

static u64 interrupt(struct usb *u, u8 ep, u8 create, u64 period, u64 n, interrupt_fn fn,
                     void *context) {
    (void)u;
    if (ep != 0x83 || context ||
        (create ? (deliver || period != 8 || n != 8 || !fn) : (!deliver || period || n || fn)))
        broken = 1;
    if (broken || (create && (blocked || halted))) return UNSUPPORTED;
    deliver = fn;
    silent = 0;
    return 0;
}

static void motion(u8 button, int dx, int dy) {
    u8 data[] = {button, dx, dy};
    if (deliver && !silent && !halted && !broken) deliver(data, sizeof(data), 0, 0);
}

static u64 next_key(struct input *in, struct key *key) {
    (void)in;
    u64 status = keys->read(keys, key);
    if (status || key->scan < 15 || key->scan > 22) return status;
    switch (key->scan) {
    case 15: /* F5. Move from the center to Processor. */
        motion(0, -80, -95);
        motion(0, -80, -95);
        break;
    case 16:
        motion(1, 8, 0);
        break;
    case 17: /* Timeout. No more data on this subscription. */
        silent = 1;
        if (deliver) deliver(0, 0, 0, 0x40);
        break;
    case 18:
        motion(0, 8, 0);
        break;
    case 19:
    case 20:
        blocked = key->scan == 20;
        halted = 1;
        if (deliver) deliver(0, 0, 0, 2); /* Stall */
        break;
    case 21:
        blocked = 0;
        break;
    case 22: /* F12. Move from the center to Bluetooth. */
        for (unsigned i = 0; i < 4; ++i) motion(0, -98, i < 2 ? -95 : 0);
        break;
    }
    return UNSUPPORTED;
}

u64 fixture_main(void *image, struct system *system) {
    static struct usb mouse = {
        .interface = face, .endpoint = endpoint, .control = control, .interrupt = interrupt};
    void *device = 0;
    if (system->bs->install(&device, &usb_id, 0, &mouse)) return UNSUPPORTED;
    keys = system->in;
    struct input input = {.read = next_key};
    struct system local;
    __builtin_memcpy_inline(&local, system, sizeof(local));
    local.in = &input;
    return efi_main(image, &local);
}
