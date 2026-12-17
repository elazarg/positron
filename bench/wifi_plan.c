/* Replay the existing INIT code on the cached bytes. All completions
 * are synthetic. The register plan is hashed, never issued. */
#include "touch/pad.h"
#include "wifi_9560.c"

enum { IMAGE=1519568, STEPS=149, BASE=0x2f9000, RECORD=80 };
_Static_assert(IMAGE <= (436-64)*PAGE && PAGE+STEPS*RECORD <= 4*PAGE,"scratch bounds");
static const u8 expected[32]={
    0x9a,0x0c,0x5d,0x93,0x86,0x46,0x94,0x2f,0x97,0x98,0xe6,0x21,0x25,0x79,0xc2,0x57,
    0x71,0xe4,0xbb,0x44,0x30,0x1c,0xd4,0x09,0xb8,0x2a,0xbe,0x36,0x1c,0xa2,0xc3,0xe0};
static struct { u32 simulated_pci, transfers, bytes, status; u8 digest[32]; } report;

static int plan(struct service *api) {
    u64 base=(u64)api->hardware-0x2dc9b8;
    if ((u64)api->config!=base+0xd190 || (u64)api->point!=base+0x6220) return -1;
    const struct boot_info *s=(const void *)(base+0x120f0);
    if (s->image_base!=base || s->image_size<BASE+440*PAGE ||
        *(volatile const u32 *)(base+0x2e7064)>64) return -1;
    void (*hash)(const u8 *,u32,u8 *)=(void *)(base+0x81a0);
    const u8 *fw=(const void *)(base+BASE+64*PAGE);
    hash(fw,IMAGE,report.digest);
    for (int i=0; i<32; i++) if (report.digest[i]!=expected[i]) return -1;
    u32 id[3]={0xa3708086,0x02800010,0x15521a56};
    if (api->config(0)==0x000d1b36) report.simulated_pci=1;
    else {
        id[0]=api->config(0x300);
        id[1]=api->config(0x308);
        id[2]=api->config(0x32c);
    }
    struct init driver;
    u8 *page=(void *)(base+BASE+436*PAGE), *records=page+PAGE;
    int state=wifi_begin(&driver,id,fw,IMAGE,page,PAGE,0xa00001000ull,0);
    for (int i=0; i<STEPS; i++) {
        u8 *item=records+i*RECORD;
        if (state==TRANSFER) {
            copy(item,(const u8 *)driver.writes,48);
            hash(page,PAGE,item+48);
            report.transfers++;
            report.bytes+=driver.writes[3].value&0x0fffffff;
        } else if (state==STATUS_OR || state==STATUS_SET) {
            copy(item,(const u8 *)driver.writes,8);
            for (int j=8; j<RECORD; j++) item[j]=0;
            report.status++;
        } else return -1;
        state=wifi_step(&driver,COMPLETE,driver.ticket,i+1,0,0);
    }
    hash(records,STEPS*RECORD,report.digest);
    return state==WAIT_ALIVE ? 0 : -1;
}

int positron(struct service *api,u32 op,u32 page,u8 *dst,u32 n) {
    if (op==START) return plan(api);
    if (op==ACTION) return -1;
    if (op!=REPORT) return 0;
    if (page==14 && n>=4) { put(dst,17); put(dst+2,0); return 4; }
    if (page!=24 || n<sizeof(report)) return -1;
    copy(dst,(const u8 *)&report,sizeof(report));
    return sizeof(report);
}
