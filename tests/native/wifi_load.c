#define POS_VERSION 27
#include "../../bench/wifi_load.c"
#include <assert.h>
#include <string.h>

/* An interrupted ring stays quarantined until a stop is acknowledged.
 * A second request must not turn a timeout into a successful stop. */
int main(void) {
    static u64 pages[15][512];
    static u32 regs[16];
    u8 out[128];
    p=pages;
    csr=regs;
    tick=1000;
    struct owner *record=(void *)p[TABLES];
    u32 status[]={0,~0u,0x100};
    for (u32 i=0; i<3; i++) {
        regs[RESET]=status[i];
        regs[GP]=12;
        record->state=QUARANTINED;
        report.stage=4;
        assert(positron(0,REPORT,27,out,sizeof(out))==128);
        assert((regs[RESET]&0x280)==0x280 && !regs[GP]);
        assert(report.stage==(i==2 ? 5 : 6));
        assert(record->state==(i==2 ? STOPPED : QUARANTINED));
        regs[RESET]=0x100;
        positron(0,REPORT,27,out,sizeof(out));
        assert(regs[RESET]==0x100 && report.stage==(i==2 ? 5 : 6));
    }
    return 0;
}
