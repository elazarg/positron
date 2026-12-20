/* Read PORTSC on the measured receiver. Never reset or address a device.
 * Keep connection, enable, reset, link, power and speed. Exclude all
 * write-one-to-clear events. No port number or address from the caller. */
#include "touch/pad.h"

static u32 ports[32], count;
int positron(struct service *api,u32 op,u32 page,u8 *dst,u32 n) {
    if (op==START) {
        u64 base=(u64)api->hardware-0x2dc9b8;
        if (page || (u64)api->config!=base+0xd190 || (u64)api->point!=base+0x6220 ||
            ((const struct boot_info *)(base+0x120f0))->image_base!=base) return -1;
        u32 id=api->config(0), lo=api->config(16);
        if ((id!=0xa36d8086 && id!=0x000d1b36) ||
            !(api->config(4)&2) || (lo&7)!=4) return -1;
        u64 bar=(lo&~15u) | (u64)api->config(20)<<32;
        u64 host=*(const u64 *)(base+0x2e7018);
        count=*(const u8 *)(base+0x2e705b);
        if (!bar || bar>=1ull<<46 || host-bar<32 || host-bar>255 || (host&3) ||
            !count || count>32) return -1;
        for (u32 i=0;i<count;i++)
            ports[i]=*(volatile const u32 *)(host+0x400+16*i)&0x3ff3;
        return 0;
    }
    if (op==TICK) return 0;
    if (op!=REPORT) return -1;
    if (page==14 && n>=4) { put(dst,POS_VERSION); put(dst+2,0); return 4; }
    if (page!=24 || n<count*4) return -1;
    copy(dst,(const u8 *)ports,count*4);
    return count*4;
}
