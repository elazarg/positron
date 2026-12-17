#define POS_VERSION 32
#include "../../bench/wifi_inspect.c"
#include <assert.h>
#include <string.h>

static u64 pages[EXTRA+COUNT][512] __attribute__((aligned(2097152)));
static u32 unit[0x500/4];

/* The state the first command left: the radio stopped, fourteen
 * pages mapped with the command page read-only, one refused write. */
static void incident(void) {
    memset(&report,0,sizeof(report));
    memset(unit,0,sizeof(unit));
    memset(pages,0,sizeof(pages));
    unit[2]=0x40660462;
    unit[3]=0x00d2008c;
    unit[7]=0xc0000000;
    *(u64 *)(unit+8)=(u64)pages;
    unit[0x34/4]=2;
    *(u64 *)(unit+0x100)=bus(CMD);
    *(u64 *)(unit+0x102)=0x8000000500000000ull|WIFI;
    *(struct owner *)pages[TABLES]=
        (struct owner){MAGIC,(u64)pages,(u64)pages[7],(u64)pages[8],WIFI,STOPPED};
    for (u32 j=0;j<COUNT;j++)
        pages[6][(bus(j)>>12)&511]=(u64)pages[EXTRA+j]|(j<CMD ? 3 : 1);
    u32 request[4]={0x0188,8,1u<<16,4u<<16}, reply[5]={16,0x188,0x40000,1,0x1135};
    memcpy(pages[EXTRA+CMD],request,sizeof(request));
    memcpy(pages[13],reply,sizeof(reply));
    pages[10][256]=3;
    pages[10][1]=3;
}
static u32 after(void) {
    compare();
    examine();
    acknowledge();
    return report.cleared;
}

int main(void) {
    u8 out[128];
    p=pages;
    vtd=unit;
    incident();
    assert(faults()==unit+0x100);
    compare();
    examine();
    assert(report.root && report.state==STOPPED && report.mappings==COUNT);
    assert(report.writable==0x1f && !report.changed && report.response[4]==0x1135);
    assert(report.cmd==bus(CMD) && report.page==report.cmd && !report.cleared);
    /* Reading the report changes nothing. */
    assert(positron(0,REPORT,24,out,sizeof(out))==sizeof(report));
    assert(unit[0x103]==0x80000005 && !report.cleared);
    assert(positron(0,REPORT,25,out,sizeof(out))==sizeof(report));
    assert(report.cleared==1 && unit[0x103]==1u<<31);
    /* A second request writes nothing more. */
    unit[0x103]=0;
    assert(positron(0,REPORT,25,out,sizeof(out))==sizeof(report) && !unit[0x103]);
    assert(positron(0,REPORT,26,out,sizeof(out))==128 && out[0]==0x88);
    /* Every other record stays for its owner. */
    incident(); unit[0x34/4]=3; assert(!after());
    incident(); unit[0x34/4]=0; assert(!after());
    incident(); unit[0x102]=0xa0; assert(!after());
    incident(); unit[0x103]=0x80000006; assert(!after());
    incident(); unit[0x103]=0xc0000005; assert(!after());
    incident(); *(u64 *)(unit+0x100)=bus(KW); assert(!after());
    incident(); *(u64 *)(unit+0x100)=bus(COUNT); assert(!after());
    incident(); *(u64 *)(unit+0x100)=(u64)pages[7]; assert(!after());
    incident(); ((struct owner *)pages[TABLES])->state=QUARANTINED; assert(!after());
    incident(); ((struct owner *)pages[TABLES])->requester=0; assert(!after());
    incident(); unit[7]=0x40000000; assert(!after());
    incident(); pages[6][(bus(TFD)>>12)&511]=0; assert(!after());
    /* A refused write to a queue page is the same kind of fault. */
    incident(); *(u64 *)(unit+0x100)=bus(TFD+3); assert(after()==1);
    /* The command page once the radio may write: the change is found. */
    incident();
    pages[6][(bus(CMD)>>12)&511]|=2;
    ((u32 *)pages[EXTRA+CMD])[3]^=0x55;
    ((u32 *)pages[EXTRA+CMD])[300]=7;
    assert(!after() && report.writable==0x3f && report.changed==2 && report.first==12);
    return 0;
}
