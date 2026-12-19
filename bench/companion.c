/* Small guest fixture. Retain only counters in a spare scratch page so
 * the next activation can check for exactly one stop on each exit path. */
#include "touch/pad.h"

static struct counts { u32 turns, requests, stops; } *events;

int positron(struct service *api,u32 op,u32 i,u8 *data,u32 n) {
    if (op==START) {
        if (i!=0x53564331 || api->config(0)!=0x000d1b36) return -1;
        u64 base=(u64)api->hardware-0x2dc9b8;
        const struct boot_info *boot=(void *)(base+0x120f0);
        if (boot->image_base!=base || boot->image_size<0x2f9000+440*4096 ||
            *(volatile u32 *)(base+0x2e7064)>439) return -1;
        events=(void *)(base+0x2f9000+439*4096);
        return i;
    }
    if (op==TICK) events->turns++;
    else if (op==PAUSE) events->stops++;
    else if (op==ACTION && i==32768 && !n) events->requests++;
    else if (op==REPORT && i==14 && n>=4) {
        put(data,POS_VERSION); put(data+2,0);
        return 4;
    } else if (op==REPORT && i==24 && n>=sizeof(*events)) {
        copy(data,(const u8 *)events,sizeof(*events));
        return sizeof(*events);
    } else return -1;
    return 0;
}
