/* Temporary trial for the original receiver only. The receiver selects a
 * PCI config address, then reads the data port. No config writes, BAR
 * probes, MMIO, AML evaluation, device reset or changes to DMA ownership. */
#include "touch/pad.h"

enum { LIMIT=96, BUSES=32, ACPI_LIMIT=8<<20 };
struct function {
    u16 bdf;
    u8 command, secondary;
    u32 id, class_rev, subsystem;
};
static struct function devices[LIMIT];
static struct {
    u32 count, buses, clipped, acpi_bytes, tables, markers, dsdt, ssdt;
} summary;

static void enumerate(struct service *api) {
    u8 queue[BUSES]={0}, visited[256]={1};
    summary.buses=1;
    for (u32 head=0; head<summary.buses; head++) {
        u32 bus=queue[head];
        for (u32 slot=0; slot<32; slot++) {
            u32 functions=1;
            for (u32 fn=0; fn<functions; fn++) {
                u32 bdf=bus*256+slot*8+fn;
                /* Receiver's configuration accessor is relative to 00:14.0. */
                u32 at=(bdf<<8)-0xa000u;
                u32 id=api->config(at);
                if ((u16)id==0xffff || !(u16)id) continue;
                if (summary.count==LIMIT) { summary.clipped|=1; return; }
                struct function *f=&devices[summary.count++];
                f->bdf=bdf;
                f->id=id;
                f->command=api->config(at+4)&7;
                f->class_rev=api->config(at+8);
                u8 type=api->config(at+12)>>16;
                if (!fn && (type&128)) functions=8;
                if (!(type&127)) f->subsystem=api->config(at+44);
                if ((type&127)!=1 || f->class_rev>>16!=0x0604) continue;
                u32 bridge=api->config(at+24);
                u8 next=bridge>>8;
                if ((u8)bridge!=bus || !next || next>(u8)(bridge>>16) || visited[next]) continue;
                f->secondary=next;
                if (summary.buses==BUSES) { summary.clipped|=2; continue; }
                visited[next]=1;
                queue[summary.buses++]=next;
            }
        }
    }
}

static u32 read32(const u8 *p) { return word(p) | word(p+2)<<16; }
static int contains(const char *s,u32 sig) {
    for (int i=0; s[4*i]; i++)
        if (read32((const u8 *)s+4*i)==sig) return i;
    return -1;
}

/* Only checksummed tables wholly in EFI ACPI reclaim memory.
 * These are literal hints, including possible copies or inactive objects.
 * Never chase an address supplied by a table or export table contents. */
static void hints(const u8 *p,u32 n) {
    u32 budget=n*2;
    for (u32 at=0; at+36<=n; at++) {
        u32 tag=read32(p+at);
        if ((u8)tag<'A' || (u8)tag>'Z') continue;
        int t=contains("DSDTSSDTFACPMCFGDMARAPICHPETLPITNHLTTPM2BGRT",tag);
        if (t<0) continue;
        u32 len=read32(p+at+4);
        if (len<36 || len>n-at || len>(2u<<20)) continue;
        if (len>budget) { summary.clipped|=4; return; }
        budget-=len;
        u8 sum=0;
        for (u32 i=0; i<len; i++) sum+=p[at+i];
        if (sum) continue;
        summary.tables|=1u<<t;
        if (t<2) {
            if (t) summary.ssdt++; else summary.dsdt++;
            for (u32 j=36; j+4<=len; j++) if (p[at+j]=='_') {
                int k=contains("_BIF_BIX_BST_PSR_BTP_BCT_BMC_BCL_BCM_BQC_DOD_DDC_LID_TMP_CRT_PSV_AC0_FST_FSL_PTS_WAK_S3_",read32(p+at+j));
                if (k>=0) summary.markers|=1u<<k;
            }
        }
        at+=len-1;
    }
}

static int inventory(struct service *api) {
    u64 base=(u64)api->hardware-0x2dc9b8;
    if ((u64)api->config!=base+0xd190 || (u64)api->point!=base+0x6220) return -1;
    const struct boot_info *s=(const void *)(base+0x120f0);
    if (s->image_base!=base || s->image_size<0x2dca00 ||
        s->map_step<40 || s->map_step%8 || !s->descriptors ||
        (u64)s->map_step*s->descriptors>256*1024) return -1;
    if (summary.buses) return -1;
    enumerate(api);
    for (u32 i=0; i<s->descriptors; i++) {
        const u64 *d=(const void *)(base+0x12130+i*s->map_step);
        if ((u32)d[0]!=9) continue;
        if (!d[1] || d[1]%4096 || !d[3] || d[3]>(ACPI_LIMIT-summary.acpi_bytes)/4096 ||
            d[1]>(1ull<<47)-d[3]*4096) { summary.clipped|=4; continue; }
        summary.acpi_bytes+=d[3]*4096;
        hints((const u8 *)d[1],d[3]*4096);
    }
    return 0;
}

int positron(struct service *api,u32 op,u32 page,u8 *dst,u32 n) {
    if (op==START) return inventory(api);
    if (op==ACTION) return -1;
    if (op!=REPORT) return 0;
    if (page==14 && n>=4) { put(dst,POS_VERSION); put(dst+2,0); return 4; }
    if (page==24 && n>=sizeof(summary)) {
        copy(dst,(const u8 *)&summary,sizeof(summary));
        return sizeof(summary);
    }
    if (page<25 || page>=25+LIMIT/8) return -1;
    u32 first=(page-25)*8;
    if (first>=summary.count) return -1;
    u32 left=summary.count-first;
    u32 size=(left<8 ? left : 8)*sizeof(struct function);
    if (size>n) return -1;
    copy(dst,(const u8 *)(devices+first),size);
    return size;
}
