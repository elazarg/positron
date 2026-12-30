/* USB Bulk-Only Transport. Only reads and synchronization are allowed.
 * No data-out stage or general command interface. */
static struct usb *drive;
/* Only the resident notebook can supply this bounded keyboard turn.
 * The terminal helpers never install one. */
static void (*transfer_turn)(int);
static u8 input_ep, output_ep;
static u32 serial, capacity, error;
enum { BULK_ERROR = 1, BAD_REQUEST, BAD_STATUS, COMMAND_FAILED, BULK_TIMEOUT };
static _Alignas(4096) u8 sector[4096];
#define SECTOR sector
static int fail(u32 code) {
    if (!error) error = code;
    return 0;
}

static int model(struct usb *u) {
    u8 d[18], f[9], e[7];
    if (!u || !u->bulk || !u->descriptor || !u->endpoint || !u->interface || u->descriptor(u, d) ||
        d[0] != 18 || d[1] != 1 || number(d + 8) != 0x000146f4 || u->interface(u, f) || f[0] != 9 ||
        f[1] != 4 || f[2] || f[3] || f[4] != 2 || f[5] != 8 || f[6] != 6 || f[7] != 0x50)
        return 0;
    input_ep = output_ep = 0;
    for (u32 i = 0; i < 2; i++) {
        if (u->endpoint(u, i, e) || e[0] != 7 || e[1] != 5 || e[3] != 2 || word(e + 4) != 1024)
            return 0;
        if (e[2] == 0x81)
            input_ep = e[2];
        else if (e[2] == 2)
            output_ep = e[2];
    }
    return input_ep && output_ep;
}
static int bulk(u8 ep, void *buffer, u32 length) {
    u64 (*send)(struct usb *, u8, void *, u64 *, u64, u32 *) = drive->bulk;
    u64 n = length;
    u32 result = 0;
    u64 status = send(drive, ep, buffer, &n, transfer_turn ? 900 : 1500, &result);
    if (result == 0x0040 || (!result && status == 0x8000000000000012ULL)) return fail(BULK_TIMEOUT);
    return (!status && n == length && !result) || fail(BULK_ERROR);
}

static int command(u8 op, u32 block, u32 n) {
    if (error || serial == ~0u) return 0;
    if (op == 0x28) {
        if (!n || n > 4096 || (n & 511) || block >= capacity || n / 512 > capacity - block)
            return fail(BAD_REQUEST);
    } else if (block || (op == 0x25 ? n != 8 : (op != 0 && op != 0x35) || n))
        return fail(BAD_REQUEST);
    u8 w[31] = {0};
    store32(w, 0x43425355);
    store32(w + 4, ++serial);
    store32(w + 8, n);
    w[12] = n ? 128 : 0;
    w[14] = op ? 10 : 6;
    w[15] = op;
    store32(w + 17, __builtin_bswap32(block));
    if (op == 0x28) w[23] = n / 512;
    if (transfer_turn) transfer_turn(1);
    int ok = bulk(output_ep, w, 31) && (!n || bulk(input_ep, sector, n)) && bulk(input_ep, w, 13);
    if (transfer_turn) transfer_turn(0);
    if (!ok || number(w) != 0x53425355 || number(w + 4) != serial || number(w + 8) > n || w[12] > 1)
        return fail(BAD_STATUS);
    /* A failed READ may report residue. It still supplies no usable
     * data. A successful command must account for every byte. */
    if (!w[12]) return !number(w + 8) || fail(BAD_STATUS);
    return op ? fail(COMMAND_FAILED) : 0;
}
static int read_one(u32 block) { return command(0x28, block, 512); }
static int ready(void) {
    for (u32 i = 0; i < 4 && !error; i++) {
        if (!command(0, 0, 0)) continue;
        if (!command(0x25, 0, 8)) return 0;
        capacity = __builtin_bswap32(number(sector)) + 1;
        return capacity == USB_BLOCKS && __builtin_bswap32(number(sector + 4)) == 512;
    }
    return 0;
}
