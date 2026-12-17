#include "../../bench/wifi_off.c"
#include <assert.h>

int main(void) {
    static _Alignas(4096) u64 p[15][512];
    static _Alignas(8) u32 unit[64], regs[16];
    vtd=unit;
    csr=regs;
    tick=1000;
    vtd[7]=TE|ROOT;
    *(volatile u64 *)(vtd+8)=(u64)p;
    struct owner *record=(void *)p[TABLES];
    *record=(struct owner){MAGIC,(u64)p,(u64)p[7],(u64)p[8],WIFI,QUARANTINED};
    u8 out[128];
    for (u32 s=0; s<8; s++) {
        record->state=s;
        assert(identify(p,2)==1);
        report.stage=identify(p,1);
        if (s==STOPPED) { assert(report.stage==4); continue; }
        assert(report.stage==1);
        assert(positron(0,REPORT,26,out,sizeof(out))==128);
        assert(!report.off && record->magic==MAGIC && !unit[6] && !regs[RESET]);
    }
    record->state=STOPPED;
    record->root+=4096;
    assert(identify(p,1)==1);
    record->root=(u64)p;
    record->requester=0;
    assert(identify(p,1)==1);
    record->state=HELD;
    record->device=0;
    report.stage=identify(p,1);
    assert(report.stage==3);
    /* A fresh stop timeout on the retired loader path. */
    positron(0,REPORT,26,out,sizeof(out));
    assert(report.step==1 && report.off==1 && record->magic==MAGIC && !unit[6]);
    /* Even a confirmed stop cannot substitute for the drain. The
     * simulated unit never completes its invalidation. */
    regs[RESET]=0x100;
    report.off=0;
    vtd[4]=0x500;
    positron(0,REPORT,26,out,sizeof(out));
    assert(report.step==2 && report.off==1 && record->magic==MAGIC && !unit[6]);
    return 0;
}
