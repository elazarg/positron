/* DISPLAY_BOOT only. Keep no firmware pointers after handoff. */
struct boot_info second;
u32 primary_philips, secondary_philips;

struct edid { u32 size; const u8 *bytes; };
static int philips(struct boot_services *bs, void *handle) {
    /* EFI_EDID_ACTIVE_PROTOCOL, then EFI_EDID_DISCOVERED_PROTOCOL. */
    static const struct guid ids[] = {
        {0xbd8c1056,0x9f36,0x44ec,{0x92,0xa8,0xa6,0x33,0x7f,0x81,0x79,0x86}},
        {0x1c0c34f6,0xd380,0x41fa,{0xa0,0x49,0x8a,0xd0,0x6c,0x1a,0x66,0xaa}}
    };
    for (u32 i = 0; i < 2; ++i) {
        void *p = 0;
        if (bs->handle_protocol(handle, ids+i, &p) || !p) continue;
        const struct edid *e = p;
        const u8 *b = e->bytes;
        if (!b || e->size < 128 || b[0] || b[7]) continue;
        u32 sum = 0;
        for (u32 j = 0; j < 128; ++j) sum += b[j];
        if (b[1] != 255 || b[2] != 255 || b[3] != 255 ||
            b[4] != 255 || b[5] != 255 || b[6] != 255) continue;
        if (sum & 255) continue;
        /* EISA PHL, product C0D2 little endian. */
        return b[8] == 0x41 && b[9] == 0x0c && b[10] == 0xd2 && b[11] == 0xc0;
    }
    return 0;
}

static u64 end_page(const struct boot_info *b) {
    return (b->framebuffer + (u64)b->stride * b->height * 4 + 4095) & ~4095ULL;
}

static int usable(const struct boot_info *b) {
    u64 begin = b->framebuffer & ~4095ULL, end = end_page(b);
    /* Bound both page table consumption and renderer arithmetic. */
    return b->width <= 16384 && b->height <= 16384 && end-begin <= (48ULL<<20) &&
        (end <= boot.image_base || begin >= boot.image_base+boot.image_size) &&
        (end <= 0x400000000000ULL || begin >= 0x400000003000ULL) &&
        (end <= 0xfee00000 || begin >= 0xfee01000);
}

static int discover(struct boot_services *bs, void *console) {
    void *handles[64], *gop = 0;
    u64 size = sizeof(handles);
    if (console && !bs->handle_protocol(console, &graphics_id, &gop))
        framebuffer(gop, &boot);
    if (!usable(&boot)) boot.framebuffer = 0;
    /* ByProtocol. A missing list must not cost the console. */
    if (bs->locate_handle && !bs->locate_handle(2, &graphics_id, 0, &size, handles)
        && size <= sizeof(handles)) {
        for (u32 i = 0; i < size / sizeof(void *); ++i) {
            struct boot_info b;
            gop = 0;
            if (bs->handle_protocol(handles[i], &graphics_id, &gop) ||
                !framebuffer(gop, &b) || !usable(&b)) continue;
            u32 match = philips(bs, handles[i]);
            if (b.framebuffer == boot.framebuffer) { primary_philips |= match; continue; }
            if (!boot.framebuffer) {
                framebuffer(gop, &boot);
                primary_philips = match;
            } else if ((!second.framebuffer || match) &&
                      (end_page(&b) <= boot.framebuffer || end_page(&boot) <= b.framebuffer)) {
                framebuffer(gop, &second);
                secondary_philips = match;
            }
        }
    }
    if (boot.framebuffer) return 1;
    gop = 0;
    return !bs->locate_protocol(&graphics_id, 0, &gop) && framebuffer(gop, &boot) && usable(&boot);
}
