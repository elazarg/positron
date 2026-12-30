/* Bulk-only transport for one otherwise unowned QEMU USB disk.
 * A stopped binding cannot issue another command. */
static const struct guid binding_id = {
    0x18a031ab, 0xb443, 0x4d1a, {0xa5, 0xc0, 12, 9, 0x26, 0x1e, 0x9f, 0x71}};
static struct usb *claimed;
static u8 incoming, outgoing;
static u32 serial;
static int enabled, live;

static int endpoints(struct usb *usb) {
    u8 f[9], e[7];
    if (!usb || !usb->interface || !usb->endpoint || !usb->bulk || usb->interface(usb, f) ||
        f[0] != 9 || f[1] != 4 || f[2] || f[3] || f[4] != 2 || f[5] != 8 || f[6] != 6 ||
        f[7] != 0x50)
        return 0;
    incoming = outgoing = 0;
    for (unsigned i = 0; i < 2; ++i) {
        if (usb->endpoint(usb, i, e) || e[0] != 7 || e[1] != 5 || !(e[2] & 15) || (e[2] & 0x70) ||
            e[3] != 2 || e[4] || e[5] != 4)
            return 0;
        if (e[2] & 128)
            incoming = e[2];
        else
            outgoing = e[2];
    }
    return incoming && outgoing;
}

static u64 supported(struct binding *b, void *device, void *p) {
    (void)b;
    (void)p;
    return enabled && device && device == selected && !claimed ? 0 : UNSUPPORTED;
}

static u64 start(struct binding *b, void *device, void *p) {
    if (supported(b, device, p)) return UNSUPPORTED;
    void *io = 0;
    u64 status = services->open(device, &usb_id, &io, b->handle, device, 0x10);
    if (status) return status; /* BY_DRIVER. An existing binding wins. */
    if (!endpoints(io)) {
        services->release(device, &usb_id, b->handle, device);
        return UNSUPPORTED;
    }
    claimed = io;
    return 0;
}

static u64 stop(struct binding *b, void *device, u64 count, void **children) {
    (void)children;
    if (!claimed || device != selected || count) return UNSUPPORTED;
    enabled = live = 0;
    u64 status = services->release(device, &usb_id, b->handle, device);
    if (!status) claimed = 0;
    return status;
}

static struct binding driver = {
    .supported = supported, .start = start, .stop = stop, .version = 0x10};

static int bulk(u8 endpoint, void *buffer, u32 length) {
    struct usb *u = claimed;
    u32 status = 0;
    u64 n = length;
    if (!live || !u) return 0;
    u64 (*transfer)(struct usb *, u8, void *, u64 *, u64, u32 *) = u->bulk;
    /* A bulk stage blocks the shared USB keyboard. Bound that pause more
     * tightly during editing. Discovery and the final check run separately. */
    u64 timeout = input_turn ? 900 : 1500;
    if (transfer(u, endpoint, buffer, &n, timeout, &status) || n != length || status || claimed != u)
        live = 0;
    return live;
}

static void put(u8 *p, u32 n) {
    for (unsigned i = 0; i < 4; ++i)
        p[i] = n >> (8 * i);
}

/* Exact-length stages. A transfer or framing fault stops further commands.
 * An intact CHECK CONDITION may be followed by a new read. */
static int command(u8 op, u32 sector, void *buffer, u32 length) {
    if (!live || serial == ~0U) return 0;
    if (input_turn) input_turn(1);
    u8 wrapper[31] = {0};
    put(wrapper, 0x43425355);
    put(wrapper + 4, ++serial);
    put(wrapper + 8, length);
    wrapper[12] = op == 0x28 || op == 0x25 || op == 0x12 ? 128 : 0;
    wrapper[14] = op && op != 0x12 ? 10 : 6;
    wrapper[15] = op;
    put(wrapper + 17, __builtin_bswap32(sector));
    if (op == 0x12) wrapper[19] = length;
    if (op == 0x28 || op == 0x2a) wrapper[23] = length / SECTOR;
    if (!bulk(outgoing, wrapper, 31) ||
        (length && !bulk(wrapper[12] ? incoming : outgoing, buffer, length)) ||
        !bulk(incoming, wrapper, 13) || little(wrapper) != 0x53425355 ||
        little(wrapper + 4) != serial || wrapper[12] > 1 ||
        little(wrapper + 8) > (wrapper[12] ? length : 0))
        live = 0;
    if (input_turn) input_turn(0);
    return live && !wrapper[12];
}

static void claim(void *image) {
    if (!services->install || !services->open || !services->release || target(services, &block_id))
        return;
    if (image) {
        driver.image = driver.handle = image;
        if (services->install(&driver.handle, &binding_id, 0, &driver)) return;
    } else if (!driver.handle)
        return;
    enabled = 1;
    u64 status = start(&driver, selected, 0);
    enabled = 0;
    if (status) return;
    live = 1;
    u8 capacity[8], inquiry[36];
    if (!command(0x12, 0, inquiry, sizeof(inquiry)) || inquiry[0] || !(inquiry[1] & 128)) {
        live = 0;
        return;
    }
    for (unsigned i = 0; live && i < 4; ++i)
        if (command(0, 0, 0, 0)) {
            if (command(0x25, 0, capacity, 8) && __builtin_bswap32(little(capacity)) == 2047 &&
                __builtin_bswap32(little(capacity + 4)) == SECTOR)
                return;
            break;
        }
    live = 0;
}
