/* Test-only handle database. No queue function exists. A rescan changes
 * the simulated PCI state. */
#include "input_view.h"

static u64 catalog_next(struct pad_catalog *c, const struct pad_device **d) {
    (void)c;
    static u32 addr = 0x2c;
    static struct pad_device item = {&route_id, 7, 1, 1, 1, &addr};
    *d = *d ? 0 : &item;
    return 0;
}

static u64 location(struct pci *p, u64 *seg, u64 *bus, u64 *dev, u64 *fn) {
    (void)p;
    *seg = *bus = *fn = 0;
    *dev = 21;
    return 0;
}

static u64 config(struct pci *p, u32 width, u32 at, u64 count, void *out) {
    (void)p;
    static unsigned scans;
    u32 *words = out;
    if (width==2 && !at && count==3) {
        words[0]=0x56781234; words[1]=0; words[2]=0x0c800000;
    } else if (width==2 && at==4) *words=1u<<20;
    else if (width==2 && at==0x34) *words=0x40;
    else if (width==2 && at==0x40) *words=1;
    else if (width==1 && at==0x44) *(u16 *)out=scans++ ? 0 : 3;
    else return UNSUPPORTED;
    return 0;
}

u64 fixture_main(void *image, struct system *sys) {
    static struct pad_catalog c = {catalog_next, 0};
    static struct pad_endpoint endpoint = {{0}, &route_id, 7, 1, 0};
    static struct pci p = {.read=config,.location=location};
    struct services *bs=sys->bs;
    void *host=0, *child=0, *dummy=0;
    if (bs->install(&host,&pad_host_id,0,&c) || bs->install(&host,&pad_enum_id,0,&c) ||
        bs->install(&host,&pci_id,0,&p) || bs->install(&child,&pad_io_id,0,&endpoint) ||
        bs->open(host,&pad_host_id,&dummy,image,child,8) ||
        bs->open(child,&pad_io_id,&dummy,image,child,16)) return UNSUPPORTED;
    return workspace(image,sys);
}
