/* Fake read-only UEFI variables. The init, menu and final checks below
 * call the same policy as the boot image, including the whole option. */
#include "../../tools/boot_cycle/path.h"
#include "../../bench/keep_file/active/route.h"

enum {
    NORMAL,
    CURRENT_ERROR,
    CURRENT_SIZE,
    CURRENT_ATTR,
    OTHER_CURRENT,
    OTHER_NEXT,
    SAME_NEXT,
    NEXT_ERROR,
    ORDER_ERROR,
    ORDER_ATTR,
    ODD,
    BIG,
    NO_ORDER,
    DUPLICATE,
    NOT_FIRST,
    OPTION_ERROR,
    OPTION_ATTR,
    INACTIVE,
    HIDDEN,
    WRONG_PORT,
    BAD_END,
    GENERIC,
    SHORT,
    TOO_BIG,
    BAD_LENGTH,
    REORDERED,
    NEW_LABEL,
    NEW_DATA,
    LAST_FAULT
};
static int fault, on_sync, requests;
/* Same PCI function, USB port, MBR signature and partition as the VM. */
static const u8 path[70] = {
    [0] = 2,     1,    12,   0, 0xd0, 0x41, 3, 10, // ACPI root
    [12] = 1,    1,    6,    0, 0,    20,          // PCI xHCI
    [18] = 3,    5,    6,    0, 0,    0,           // USB
    [24] = 4,    1,    42,   0, 1,                 // hard drive
    [32] = 0,    8,                                // LBA 2048
    [40] = 0,    0x30, 1,                          // 77824 sectors
    [48] = 0x41, 0xeb, 0x2f, 4,                    // MBR signature
    [64] = 1,    1,                                // PC AT partition
    [66] = 127,  255,  4,    0,                    // end
};
static struct ticket ticket;

static int named(const u16 *a, const u16 *b) {
    while (*a && *a == *b) {
        ++a;
        ++b;
    }
    return *a == *b;
}

static u64 read_var(const u16 *name, const struct guid *vendor, u32 *attrs, u64 *n, void *data) {
    assert(vendor == &global && data && n);
    ++requests;
    if (named(name, u"BootCurrent")) {
        assert(*n == 2 && attrs);
        *n = fault == CURRENT_SIZE ? 1 : 2;
        *attrs = fault == CURRENT_ATTR ? 7 : 6;
        *(u16 *)data = fault == OTHER_CURRENT ? 3 : 0x01af;
        return fault == CURRENT_ERROR;
    }
    if (named(name, u"BootNext")) {
        assert(*n == 2);
        *(u16 *)data = fault == SAME_NEXT ? 0x01af : 3;
        if (fault == OTHER_NEXT || fault == SAME_NEXT) return 0;
        return fault == NEXT_ERROR ? 1 : 0x800000000000000eULL;
    }
    assert(*n == 2048 && attrs);
    if (named(name, u"BootOrder")) {
        u16 order[] = {0x1af, 3, 4};
        if (fault == NOT_FIRST) order[0] = 2;
        if (fault == DUPLICATE) order[2] = 3;
        if (fault == REORDERED) order[2] = 5;
        memcpy(data, order, sizeof(order));
        *attrs = fault == ORDER_ATTR ? 6 : 7;
        *n = fault == ODD ? 3 : fault == BIG ? 2050 : fault == NO_ORDER ? 0 : sizeof(order);
        return fault == ORDER_ERROR;
    }
    assert(named(name, u"Boot01AF"));
    *attrs = fault == OPTION_ATTR ? 6 : 7;
    u8 opt[39] = {1, 0, 0, 0, 28, 0, 'U', 0, 0, 0};
    memcpy(opt + 10, path, 24);
    memcpy(opt + 34, path + 66, 4);
    if (fault == INACTIVE) opt[0] = 0;
    if (fault == HIDDEN) opt[0] |= 8;
    if (fault == NEW_LABEL) opt[6] = 'X';
    if (fault == BAD_LENGTH) opt[4]++;
    if (fault == WRONG_PORT) opt[32]++;
    if (fault == BAD_END) opt[34] = 0;
    if (fault == GENERIC) opt[29] = 15;
    if (fault == NEW_DATA) opt[38] = 1;
    memcpy(data, opt, sizeof(opt));
    *n = fault == SHORT ? 5 : fault == TOO_BIG ? 2049 : sizeof(opt);
    return fault == OPTION_ERROR;
}

static struct boot_reader table;
static struct system order_sys;
static void init_order(void) {
    assert(boot_partition(&ticket, path, sizeof(path)));
    table = (struct boot_reader){
        .header = {.signature = 0x56524553544e5552ULL, .size = sizeof(table)}, .get = read_var};
    order_sys.runtime = &table;
    fault = on_sync = NORMAL;
    requests = 0;
    assert(remember_route(&order_sys, &ticket) && requests == 4);
}
int can_restart(void *parent) {
    assert(parent == &image);
    return usb_first();
}

static void check_order(void) {
    assert(!remember_route(0, &ticket));
    init_order();
    assert(usb_first());
    table.header.size--;
    assert(!usb_first());
    table.header.size++;
    table.header.signature++;
    assert(!usb_first());
    table.header.signature--;
    table.get = 0;
    assert(!usb_first());
    order_sys.runtime = 0;
    assert(!usb_first());
    for (int i = 1; i < LAST_FAULT; ++i) {
        init_order();
        fault = i;
        assert(!usb_first());
        /* A valid but changed suffix or label can be the initial state
         * of another boot. It cannot replace the one already observed. */
        int valid_here = i == REORDERED || i == NEW_LABEL || i == NEW_DATA;
        assert(remember_route(&order_sys, &ticket) == valid_here);
        assert(usb_first() == valid_here);
        fault = NORMAL;
        assert(!usb_first());
    }
}
