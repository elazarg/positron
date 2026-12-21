/* v0.13.4 diagnostic. Compare the selector's loaded path with the current
 * boot option. No disk operations, writes, reset or selection service. */
#include "touch/pad.h"
#include "../../tools/boot_cycle/efi.h"
#include "partition.h"

struct result {
    u32 loaded_port, option_port, exact, active, parent_matches, only_port_differs;
    u32 loaded_bytes, option_bytes, first_node, after_usb;
    u32 same_partition, default_loader, extra_bytes, short_match;
};
static struct result report;
static u8 option[2048];

static int compare(const struct ticket *t, const u8 *data, u32 n, struct result *r) {
    if (!t || !t->path || t->path_size < 52 || t->path_size > PATH_CAP || n < 12 ||
        n > sizeof(option))
        return 0;
    struct ticket seen = {0};
    if (!boot_partition(&seen, t->path, t->path_size) || seen.port != t->port) return 0;
    u32 len = word(data + 4), pos = 6;
    while (pos + 2 <= n && word(data + pos)) pos += 2;
    if (pos + 2 > n || len < 4 || len > n - pos - 2) return 0;
    const u8 *p = data + pos + 2;
    if (!path_end(p + len - 4)) return 0;
    r->exact = boot_option(t, data, n);
    r->loaded_port = t->port;
    r->active = number(data) & 1;
    r->loaded_bytes = t->path_size;
    r->option_bytes = len;
    r->first_node = word(p);
    r->same_partition = short_partition(t, p, len);
    r->default_loader = short_loader(p, len);
    r->extra_bytes = n - pos - 2 - len;
    r->short_match = short_option(t, data, n);
    u32 usb = t->path_size - 52;
    for (u32 at = 0; at + 4 <= len - 4;) {
        u32 size = word(p + at + 2);
        if (size < 4 || size > len - 4 - at) return 0;
        if (word(p + at) == 0x0503 && size == 6) {
            r->option_port = p[at + 4] + 1;
            r->after_usb = word(p + at + 6);
            r->parent_matches = usb == at && same(t->path, p, at);
            /* Compare a local copy only. Never use this as a boot option. */
            if (r->parent_matches && t->port != r->option_port) {
                u8 path[PATH_CAP];
                copy(path, t->path, t->path_size);
                path[usb + 4] = p[at + 4];
                seen.path = path;
                r->only_port_differs = boot_option(&seen, data, n);
            }
            break;
        }
        at += size;
    }
    return 1;
}

static int read_route(struct service *api) {
    if (!api || !api->hardware) return 0;
    u64 base = (u64)api->hardware - 0x2dc9b8;
    if ((u64)api->config != base + 0xd190 || (u64)api->point != base + 0x6220) return 0;
    const struct boot_info *screen = (void *)(base + 0x120f0);
    if (screen->image_base != base || screen->image_size < 0x8be008 ||
        !same((const u8 *)(base + 0x1206c), (const u8 *)"d6a85b17e624fa29", 16))
        return 0;
    const struct ticket *t = *(struct ticket **)(base + 0x8be000);
    if (!t || t->magic != TICKET_MAGIC || !runtime_ok(t->rt) || t->boot >= NO_BOOT) return 0;
    u16 id = 0, name[] = u"Boot0000";
    u32 attrs = 0;
    u64 n = 2;
    if (t->rt->get(u"BootCurrent", &variables, 0, &n, &id) || n != 2 || id != t->boot) return 0;
    for (u32 i = 0; i < 4; i++) name[7 - i] = "0123456789ABCDEF"[(id >> (i * 4)) & 15];
    n = sizeof(option);
    if (t->rt->get(name, &variables, &attrs, &n, option) || n > sizeof(option) || (attrs & 7) != 7)
        return 0;
    return compare(t, option, n, &report);
}

int positron(struct service *api, u32 op, u32 page, u8 *dst, u32 n) {
    if (op == START) return page == 0x53564331 && read_route(api) ? (int)page : -1;
    if (op == PAUSE || op == TICK) return 0;
    if (op != REPORT) return -1;
    if (page == 14 && n >= 4) {
        store32(dst, POS_VERSION);
        return 4;
    }
    if (page != 24 || n < sizeof(report) || !report.loaded_port) return -1;
    copy(dst, (const u8 *)&report, sizeof(report));
    return sizeof(report);
}
