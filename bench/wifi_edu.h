/* Disposable Q35 guest ONLY. EDU stands in for the 00:14.3 requester.
 * Shared by the driver trial and the replacement that retires its page. */
#include "touch/pad.h"

enum { EDU=0xa3, FAR=0x100, TE=1u<<31, ROOT=1u<<30, WAIT=1200, TABLES=9,
       HELD=1, QUARANTINED, FREE, MAGIC=0x314e574f }; /* OWN1 */
static volatile u32 *const vtd=(void *)0xfed90000ull;
static const u64 value=0xa37012345a5a1234ull;

/* Written beside the tables. It outlives the bank that wrote it.
 * A requester of zero means no device may reach the page. */
struct owner { u64 magic, root, page, device; u32 requester, state; };

static int wait(volatile u32 *reg,u32 mask,u32 expected,u64 timeout) {
    u64 then=ticks();
    do {
        if ((*reg&mask)==expected) return 0;
        __asm__ volatile("pause");
    } while (ticks()-then<timeout);
    return -1;
}
/* EDU moves eight bytes 100 ms after each command and never starts alone. */
static int dma(volatile u64 *ctl,u64 src,u64 dst,u32 cmd,u64 timeout) {
    if (ctl[3]&1) return -1;
    ctl[0]=src;
    ctl[1]=dst;
    ctl[2]=8;
    ctl[3]=cmd;
    return wait((volatile u32 *)&ctl[3],1,0,timeout);
}
/* Units differ in where these registers sit. QEMU and the Predator do. */
static volatile u32 *faults(void) { return vtd+((vtd[2]>>24)|(vtd[3]&3)<<8)*4; }
static volatile u32 *iotlb(void) { return vtd+(vtd[4]>>8&0x3ff)*4+2; }
/* Flush every cached translation, draining transfers where the unit can. */
static int flush(u64 timeout) {
    volatile u32 *reg=iotlb();
    *(volatile u64 *)reg=1ull<<63|1ull<<60|(u64)(vtd[3]>>22&3)<<48;
    return wait(reg+1,1u<<31,0,timeout) || !(reg[1]&0x0e000000);
}
/* A decoded EDU at a configuration address, or zero. */
static volatile u64 *edu(struct service *api,u32 at) {
    u32 bar=api->config(at+16);
    if (api->config(at)!=0x11e81234 || !(api->config(at+4)&2) || (bar&0xfffff) ||
        bar<0x10000000 || bar>=0xfec00000 || *(volatile u32 *)(u64)bar!=0x010000edu) return 0;
    return (void *)((u64)bar+0x80);
}
/* The pinned receiver, its scratch pages and the EDU at 00:14.3, or zero. */
static u64 locate(struct service *api,volatile u64 **ctl) {
    u64 base=(u64)api->hardware-0x2dc9b8;
    if ((u64)api->config!=base+0xd190 || (u64)api->point!=base+0x6220 ||
        api->config(0)!=0x000d1b36) return 0;
    const struct boot_info *s=(const void *)(base+0x120f0);
    if (s->image_base!=base || s->image_size<0x2f9000+64*4096 ||
        *(volatile u32 *)(base+0x2e7064)>48 || !api->clock || api->clock>10000000 ||
        !(*ctl=edu(api,0x300))) return 0;
    u64 start=base+0x2f9000+48*4096;
    return (start&4095) || start+(TABLES+1)*4096>0x10000000 ? 0 : start;
}
