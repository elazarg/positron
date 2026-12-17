/* The Predator's 00:14.3 behind its shared remapping unit, or the Q35
 * guest that rehearses the same register writes. Volatile state only. */
#include "touch/pad.h"

enum { WIFI=0xa3, TE=1u<<31, ROOT=1u<<30, KEEP=0x96ffffff, WAIT=1200, TABLES=9,
       HELD=1, QUARANTINED, FREE, STOPPED, MAGIC=0x324e574f }; /* OWN2 */
static volatile u32 *vtd;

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
static volatile u32 *faults(void) { return vtd+((vtd[2]>>24)|(vtd[3]&3)<<8)*4; }
static volatile u32 *iotlb(void) { return vtd+(vtd[4]>>8&0x3ff)*4+2; }
/* Flush every cached translation, draining transfers where the unit can. */
static int flush(u64 timeout) {
    volatile u32 *reg=iotlb();
    *(volatile u64 *)reg=1ull<<63|1ull<<60|(u64)(vtd[3]>>22&3)<<48;
    return wait(reg+1,1u<<31,0,timeout) || !(reg[1]&0x0e000000);
}
/* The Predator's unit does not snoop CPU caches when it walks tables. */
static void sync(volatile void *p,u32 n) {
    for (u32 i=0; i<n; i+=64)
        __asm__ volatile("clflush (%0)" :: "r"((volatile u8 *)p+i) : "memory");
    __asm__ volatile("mfence" ::: "memory");
}
/* One command. Keep every enable the unit already reports. */
static int command(u32 bit,u32 expected,u64 timeout) {
    vtd[6]=(vtd[7]&KEEP&~bit)|expected;
    return wait(vtd+7,bit,expected,timeout);
}
/* The pinned receiver on a known board. Selects that board's unit and
 * returns ten scratch pages between the USB area and the firmware. */
static u64 locate(struct service *api,u32 *board) {
    u64 base=(u64)api->hardware-0x2dc9b8;
    if ((u64)api->config!=base+0xd190 || (u64)api->point!=base+0x6220) return 0;
    const struct boot_info *s=(const void *)(base+0x120f0);
    if (s->image_base!=base || s->image_size<0x2f9000+64*4096 ||
        *(volatile u32 *)(base+0x2e7064)>48 || !api->clock || api->clock>10000000) return 0;
    if (api->config(0)==0xa36d8086 && api->config(0x300)==0xa3708086 &&
        api->config(0x308)==0x02800010 && api->config(0x32c)==0x15521a56) {
        *board=1;
        vtd=(void *)0xfed91000ull;
    } else if (api->config(0)==0x000d1b36) {
        *board=2;
        vtd=(void *)0xfed90000ull;
    } else return 0;
    u64 start=base+0x2f9000+48*4096;
    return (start&4095) || (start+(TABLES+1)*4096)>>36 ? 0 : start;
}
