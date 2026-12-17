/* db35776, installed generation 12. Read-only. Places each PCI function
 * under a remapping unit and lists the firmware reservations it needs.
 * No config or MMIO writes. No table address leaves the machine. */
#include "touch/pad.h"

enum { LIMIT=96, BUSES=32, UNITS=4, REGIONS=8, NONE=255, MANY=254 };
struct function { u16 bdf; u8 unit, regions; u32 id, class_rev; u8 secondary, last, pad[2]; };
struct unit { u32 cap[2], ecap[2], version, status; u8 all, scopes, other, sampled; u32 pad; };
struct region { u32 pages; u8 scopes, unresolved, pad[2]; };
static struct function devices[LIMIT];
static struct unit units[UNITS];
static struct region regions[REGIONS];
static struct {
    u32 board, count, buses, clipped, tables, malformed, units, regions,
        unplaced, conflicts, other, unknown, unresolved;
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
                u32 at=(bdf<<8)-0xa000u, id=api->config(at);
                if ((u16)id==0xffff || !(u16)id) continue;
                if (summary.count==LIMIT) { summary.clipped|=1; return; }
                struct function *f=&devices[summary.count++];
                f->bdf=bdf;
                f->unit=NONE;
                f->id=id;
                f->class_rev=api->config(at+8);
                u8 type=api->config(at+12)>>16;
                if (!fn && (type&128)) functions=8;
                if ((type&127)!=1 || f->class_rev>>16!=0x0604) continue;
                u32 bridge=api->config(at+24);
                u8 next=bridge>>8, last=bridge>>16;
                if ((u8)bridge!=bus || !next || next>last || visited[next]) continue;
                f->secondary=next;
                f->last=last;
                if (summary.buses==BUSES) { summary.clipped|=2; continue; }
                visited[next]=1;
                queue[summary.buses++]=next;
            }
        }
    }
}

static u32 get(const u8 *p) { return word(p) | word(p+2)<<16; }
static u64 addr(const u8 *p) { return get(p) | (u64)get(p+4)<<32; }
static int find(u32 bdf) {
    for (u32 i=0; i<summary.count; i++) if (devices[i].bdf==bdf) return i;
    return -1;
}
/* A scope names one function by a path of slots through bridges. Mark
 * it, and for a bridge scope everything below it. Zero if it names
 * nothing that enumeration found. */
static int cover(const u8 *s,u32 unit,int region) {
    int at=-1;
    u32 bus=s[5];
    for (u32 j=6; j<s[1]; j+=2) {
        if (at>=0 && !(bus=devices[at].secondary)) return 0;
        if (s[j]>31 || s[j+1]>7 || (at=find(bus*256+s[j]*8+s[j+1]))<0) return 0;
    }
    if (at<0) return 0;
    const struct function *t=&devices[at];
    for (u32 i=0; i<summary.count; i++) {
        struct function *f=&devices[i];
        u32 b=f->bdf>>8;
        if (f!=t && !(s[0]==2 && t->secondary && b>=t->secondary && b<=t->last)) continue;
        if (region>=0) f->regions|=1u<<region;
        else f->unit=f->unit==NONE || f->unit==unit ? unit : MANY;
    }
    return 1;
}
/* Only the two fixed chipset windows. These reads have no side effects. */
static void sample(struct unit *u,u64 base) {
    if (base!=0xfed90000 && base!=0xfed91000) return;
    volatile const u32 *reg=(const void *)base;
    u->version=reg[0];
    u->status=reg[7];
    if (!u->version || u->version>255 || u->status==~0u) return;
    for (u32 i=0; i<2; i++) {
        u->cap[i]=reg[2+i];
        u->ecap[i]=reg[4+i];
    }
    u->sampled=1;
}

/* Segment zero only. An explicit scope wins over the unit that takes
 * every remaining function. Two different explicit units conflict. */
static int place(const u8 *p,u32 n) {
    u32 fallback=0;
    if (n<48) return -1;
    for (u32 at=48; at<n;) {
        if (n-at<4) return -1;
        const u8 *entry=p+at;
        u32 type=word(entry), size=word(entry+2), head=type ? 24 : 16, id=0;
        if (size<4 || size>n-at) return -1;
        at+=size;
        if (type>1) continue;
        if (size<head) return -1;
        if (word(entry+6)) continue;
        struct unit *u=0;
        struct region *r=0;
        if (!type) {
            if (summary.units==UNITS) { summary.clipped|=4; continue; }
            u=&units[summary.units];
            id=++summary.units;
            if (entry[4]&1) {
                if (fallback) return -1;
                fallback=id;
                u->all=1;
            }
            sample(u,addr(entry+8));
        } else {
            u64 first=addr(entry+8), last=addr(entry+16);
            if (last<first || (first&4095) || (~last&4095) || (last-first)>>44) return -1;
            if (summary.regions==REGIONS) { summary.clipped|=8; continue; }
            r=&regions[summary.regions++];
            r->pages=(last-first+1)>>12;
        }
        for (u32 j=head; j<size;) {
            const u8 *s=entry+j;
            if (size-j<6 || s[1]<6 || s[1]>size-j || (s[1]&1)) return -1;
            j+=s[1];
            if (!s[0] || s[0]>5) summary.unknown++;
            else if (s[0]>2) { summary.other++; if (u) u->other++; }
            else if (u) { u->scopes++; summary.unresolved+=!cover(s,id,-1); }
            else { r->scopes++; r->unresolved+=!cover(s,0,r-regions); }
        }
    }
    for (u32 i=0; i<summary.count; i++) {
        struct function *f=&devices[i];
        if (f->unit==NONE && fallback) f->unit=fallback;
        summary.unplaced+=f->unit==NONE;
        summary.conflicts+=f->unit==MANY;
    }
    return 0;
}

static int survey(struct service *api) {
    u64 base=(u64)api->hardware-0x2dc9b8;
    if ((u64)api->config!=base+0xd190 || (u64)api->point!=base+0x6220) return -1;
    const struct boot_info *s=(const void *)(base+0x120f0);
    if (s->image_base!=base || s->image_size<0x2dca00 || s->map_step<40 || s->map_step%8 ||
        !s->descriptors || (u64)s->map_step*s->descriptors>256*1024 || summary.buses) return -1;
    if (api->config(0)==0xa36d8086 && api->config(0x300)==0xa3708086) summary.board=1;
    else if (api->config(0)==0x000d1b36) summary.board=2;
    else return -1;
    enumerate(api);
    const u8 *found=0;
    u32 len=0, budget=8<<20;
    for (u32 i=0; i<s->descriptors; i++) {
        const u64 *d=(const void *)(base+0x12130+i*s->map_step);
        if ((u32)d[0]!=9) continue;
        if (!d[1] || d[1]%4096 || !d[3] || d[3]>budget/4096 ||
            d[1]>(1ull<<47)-d[3]*4096) return -1;
        const u8 *p=(const void *)d[1];
        u32 n=d[3]*4096;
        budget-=n;
        for (u32 j=0; j+48<=n; j++) {
            if (get(p+j)!=0x52414d44) continue;
            u32 size=get(p+j+4);
            if (size<48 || size>n-j || size>65536) continue;
            u8 sum=0;
            for (u32 k=0; k<size; k++) sum+=p[j+k];
            if (sum) continue;
            found=p+j;
            summary.tables++;
            len=size;
        }
    }
    if (summary.tables==1 && place(found,len)) summary.malformed=1;
    return 0;
}

static int send(u8 *dst,u32 n,const void *src,u32 size) {
    if (size>n) return -1;
    copy(dst,src,size);
    return size;
}
int positron(struct service *api,u32 op,u32 page,u8 *dst,u32 n) {
    if (op==START) return survey(api);
    if (op==ACTION) return -1;
    if (op!=REPORT) return 0;
    if (page==14 && n>=4) { put(dst,19); put(dst+2,0); return 4; }
    if (page==24) return send(dst,n,&summary,sizeof(summary));
    if (page==40) return send(dst,n,units,sizeof(units));
    if (page==41) return send(dst,n,regions,sizeof(regions));
    if (page<25 || (page-25)*8>=summary.count) return -1;
    u32 left=summary.count-(page-25)*8;
    return send(dst,n,devices+(page-25)*8,(left<8 ? left : 8)*sizeof(struct function));
}
