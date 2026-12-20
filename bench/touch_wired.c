/* One configuration check on the old station. Always request release
 * before returning from START, even if the operator disconnected. */
#include "pad.h"
extern u32 wired(u64,u32,u32 *);
static u32 result[5];

int positron(struct service *api,u32 op,u32 page,u8 *data,u32 n) {
    if (op==START) {
        u64 base=(u64)api->hardware-0x2dc9b8;
        if (page || (u64)api->config!=base+0xd190 || (u64)api->point!=base+0x6220 ||
            ((const struct boot_info *)(base+0x120f0))->image_base!=base) return -1;
        u32 state[16]={0};
        wired(base,1,state);
        copy((u8 *)result,(u8 *)state,16);
        wired(base,0,state);
        result[4]=state[0];
        return 0;
    }
    if (op==TICK) return 0;
    if (op!=REPORT) return -1;
    if (page==14 && n>=4) { put(data,POS_VERSION); put(data+2,0); return 4; }
    if (page!=24 || n<sizeof(result)) return -1;
    copy(data,(u8 *)result,sizeof(result));
    return sizeof(result);
}
