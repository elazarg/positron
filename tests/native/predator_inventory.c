/* Use the actual trial with fake config space. No machine I/O. */
#define POS_VERSION 13
#include "../../bench/predator_inventory.c"
#include <assert.h>
#include <string.h>

static u32 config(u32 index) {
    u32 bdf=(index+0xa000)>>8, reg=index&255;
    if (bdf!=0 && bdf!=1 && bdf!=0x100 && bdf!=0x108) {
        assert(!reg);
        return ~0u;
    }
    switch (reg) {
    case 0: return 0x12348086;
    case 4: return ~0u;
    case 8: return bdf==0 || bdf==0x108 ? 0x06040001 : 0x02000001;
    case 12: return bdf==0 ? 0x810000 : bdf==0x108 ? 0x010000 : 0;
    case 24: return bdf==0 ? 0x10100 : 0x10101; /* cycle */
    case 44: return 0x5566aabb;
    default: assert(0); return 0;
    }
}

int main(void) {
    struct service api={.config=config};
    enumerate(&api);
    assert(summary.buses==2 && summary.count==4 && !summary.clipped);
    assert(devices[0].secondary==1 && !devices[0].subsystem);
    assert(devices[1].bdf==1 && devices[1].subsystem==0x5566aabb);
    assert(devices[2].bdf==0x100 && devices[2].command==7);
    assert(!devices[3].secondary);
    u8 out[128];
    assert(positron(&api,ACTION,25,out,128)<0);
    assert(positron(&api,REPORT,25,out,63)<0);
    assert(positron(&api,REPORT,25,out,128)==64);
    assert(positron(&api,REPORT,26,out,128)<0);
    assert(positron(&api,REPORT,65535,out,128)<0);

    u8 table[44]={0};
    memcpy(table,"DSDT",4);
    table[4]=44;
    memcpy(table+36,"_BST_PSR",8);
    for (int i=0;i<44;i++) if (i!=9) table[9]-=table[i];
    hints(table,43);
    table[9]++;
    hints(table,44);
    assert(!summary.tables && !summary.markers);
    table[9]--;
    hints(table,44);
    assert(summary.dsdt==1 && summary.tables==1 && summary.markers==12);
    return 0;
}
