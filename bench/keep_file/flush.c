/* Temporary companion for the confirmed v0.13.4 dashboard. Recheck the
 * selector around one cache synchronization. No LBA or data from the host. */
#include "../boot_cycle/usb.h"
#include "../boot_cycle/volume.h"
#include "../../tools/boot_cycle/path.h"
#include "touch/verify.h"

u8 modulus[257];
void sha256(const u8 *p, u32 size, u8 *out) {
    ((void (*)(const u8 *, u32, u8 *))(base + 0x81a0))(p, size, out);
}
static struct {
    u32 fault, checked, synchronized, rechecked, released;
} report;

static int dashboard(const struct ticket *t, const u8 *digest) {
    return (bound(t) && file_sector(512) && empty(SECTOR, 512) && file_sector(1024) &&
            envelope(SECTOR, 1) && number(SECTOR + 8) == 2 && number(SECTOR + 12) == t->length &&
            number(SECTOR + 20) == KEEP_BOOT && same(SECTOR + 24, digest, 32) &&
            verified_release(SECTOR)) || fail(39);
}

static void finish(struct service *api) {
    const struct boot_info *screen = (void *)(base + 0x120f0);
    if (screen->image_size < 0x8be008 ||
        !same((const u8 *)(base + 0x1206c), (const u8 *)"d6a85b17e624fa29", 16)) {
        fail(1);
        return;
    }
    const struct ticket *t = *(struct ticket **)(base + 0x8be000);
    struct ticket seen;
    if (!t || t->magic != TICKET_MAGIC || t->kind != KEEP_BOOT || t->slot != 1 ||
        t->sequence != 2 || !t->running || t->length < 512 || t->length > WINDOW ||
        !boot_partition(&seen, t->path, t->path_size) || seen.path_size != t->path_size ||
        seen.port != t->port || seen.disk != t->disk || seen.sectors != t->sectors ||
        empty(t->binding, 32)) {
        fail(2);
        return;
    }
    u8 digest[32];
    sha256(t->running, t->length, digest);
    copy(modulus, (const u8 *)(base + 0x62140), 256);
    if (!attach(t->port, api->clock) || !ready(api) || !partition(t) || !find_file() ||
        !dashboard(t, digest))
        return;
    report.checked = 1;
    if (!transport(0x35, 0, 0)) return;
    report.synchronized = 1;
    report.rechecked = dashboard(t, digest);
}

int positron(struct service *api, u32 op, u32 page, u8 *dst, u32 n) {
    if (op == START) {
        if (page != 0x53564331 || !host(api)) return -1;
        finish(api);
        report.released = release();
        report.fault = error;
        return page;
    }
    if (op == PAUSE || op == TICK) return 0;
    if (op != REPORT) return -1;
    if (page == 14 && n >= 4) {
        store32(dst, POS_VERSION);
        return 4;
    }
    if (page != 24 || n < sizeof(report)) return -1;
    copy(dst, (u8 *)&report, sizeof(report));
    return sizeof(report);
}
