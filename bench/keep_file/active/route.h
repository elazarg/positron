/* Read-only. Match the current entry and complete boot order before
 * offering a restart, on R, and after returning from the USB handoff. */
struct boot_reader {
    struct header header;
    void *prior[6];
    u64 (*get)(const u16 *, const struct guid *, u32 *, u64 *, void *);
};
OFFSET(boot_reader, get, 72);
static const struct guid global = {
    0x8be4df61, 0x93ca, 0x11d2, {0xaa, 0x0d, 0x00, 0xe0, 0x98, 0x03, 0x2b, 0x8c}};

static int route(struct system *sys, const struct ticket *t, u8 *identity) {
    struct boot_reader *rt = sys ? sys->runtime : 0;
    if (!rt || rt->header.signature != 0x56524553544e5552ULL || rt->header.size < sizeof(*rt) ||
        !rt->get)
        return 0;
    u16 id = 0, next = 0, name[] = u"Boot0000";
    u32 attrs = 0;
    u64 n = sizeof(id);
    if (rt->get(u"BootCurrent", &global, &attrs, &n, &id) || n != 2 || attrs != 6) return 0;
    n = sizeof(next);
    if (rt->get(u"BootNext", &global, 0, &n, &next) != 0x800000000000000eULL) return 0;
    u8 bytes[2048];
    n = sizeof(bytes);
    attrs = 0;
    if (rt->get(u"BootOrder", &global, &attrs, &n, bytes) || attrs != 7 || n < 2 ||
        n > sizeof(bytes) || (n & 1) || word(bytes) != id)
        return 0;
    for (u32 i = 2; i < n; i += 2)
        for (u32 j = 0; j < i; j += 2)
            if (word(bytes + i) == word(bytes + j)) return 0;
    sha256(bytes, n, identity);
    for (u32 i = 0; i < 4; ++i)
        name[7 - i] = "0123456789ABCDEF"[(id >> (i * 4)) & 15];
    n = sizeof(bytes);
    attrs = 0;
    if (rt->get(name, &global, &attrs, &n, bytes) || attrs != 7 || n > sizeof(bytes) ||
        !boot_option(t, bytes, n) || number(bytes) != 1)
        return 0;
    sha256(bytes, n, identity + 32);
    return 1;
}

static struct system *firmware;
static const struct ticket *boot_source;
static u8 initial[64];

static int remember_route(struct system *sys, const struct ticket *t) {
    firmware = sys;
    boot_source = route(sys, t, initial) ? t : 0;
    return boot_source != 0;
}

static int usb_first(void) {
    u8 now[64];
    return boot_source && route(firmware, boot_source, now) && same(initial, now, sizeof(now));
}
