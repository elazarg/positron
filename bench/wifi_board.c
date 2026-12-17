/* db35776, installed generation 12. Read-only candidate for 00:14.3.
 * No caller-supplied PCI indices, pointers, MMIO writes or DMA. */
#include "touch/pad.h"

struct findings {
    u32 board, command, power, sampled, revision, radio, reset, control;
    u32 usb_pages, staging_bytes, tables, malformed, units, wifi, usb, reservations;
    u32 wifi_reserved, usb_reserved, version, translation, scope_unknown;
    u32 bar_flags, aperture, pass_through, address_widths, superpages;
};
static struct findings result;
static u32 get(const u8 *p) { return word(p) | word(p+2)<<16; }
static u64 addr(const u8 *p) { return get(p) | (u64)get(p+4)<<32; }

/* Segment zero only. Both endpoints are on the root bus. A bridge scope
 * cannot cover them. Prefer an explicit endpoint over the fallback. */
struct unit { u64 base; u32 id; };
static int dmar(struct findings *r,const u8 *p,u32 n) {
    struct unit fallback={0}, wifi={0}, usb={0};
    if (n<48) return -1;
    for (u32 at=48; at<n;) {
        if (n-at<4) return -1;
        const u8 *entry=p+at;
        u32 type=word(entry), size=word(entry+2);
        if (size<4 || size>n-at) return -1;
        at+=size;
        if (type>1) continue;
        u32 head=type==0 ? 16 : 24;
        if (size<head) return -1;
        if (word(entry+6)) continue;
        struct unit u={addr(entry+8),0};
        if (type==0) {
            u.id=++r->units;
            if (entry[4]&1) {
                if (fallback.id) return -1;
                fallback=u;
            }
        } else r->reservations++;
        for (u32 j=head; j<size;) {
            const u8 *s=entry+j;
            if (size-j<6 || s[1]<6 || s[1]>size-j || (s[1]&1)) return -1;
            j+=s[1];
            if (s[0]!=1) {
                if (!s[0] || s[0]>5) r->scope_unknown++;
                continue;
            }
            if (s[1]<8) return -1;
            if (s[5] || s[1]!=8 || s[6]!=20 || (s[7] && s[7]!=3)) continue;
            if (type==1) {
                if (s[7]) r->wifi_reserved++; else r->usb_reserved++;
                continue;
            }
            struct unit *dst=s[7] ? &wifi : &usb;
            if (dst->id) return -1;
            *dst=u;
        }
    }
    if (!wifi.id) wifi=fallback;
    if (!usb.id) usb=fallback;
    r->wifi=wifi.id;
    r->usb=usb.id;
    /* Only the fixed chipset register window and only after table validation. */
    if (r->board==1 && wifi.id && wifi.base==0xfed91000) {
        volatile const u32 *reg=(const void *)wifi.base;
        u32 version=reg[0], status=reg[7];
        if (version && version<=255 && status!=~0u) {
            r->version=version;
            r->translation=1+(status>>31);
            r->pass_through=(reg[4]>>6)&1;
            r->address_widths=(reg[2]>>8)&31;
            r->superpages=(reg[3]>>2)&15;
        }
    }
    return 0;
}

/* Reject overlap with any EFI-described RAM or reserved allocation. */
static int aperture(const struct boot_info *s,u64 base,u32 bar) {
    u64 start=bar&~15u;
    if (start<0x80000000 || start>=0xfec00000 || (start&0x3fff)) return 0;
    for (u32 i=0; i<s->descriptors; i++) {
        const u64 *d=(const void *)(base+0x12130+i*s->map_step);
        if ((u32)d[0]==11 || d[1]>=start+16384) continue;
        if (d[1]>start || d[3]>(start-d[1])/4096) return 0;
    }
    return 1;
}

static int scan(struct service *api) {
    u64 base=(u64)api->hardware-0x2dc9b8;
    if ((u64)api->config!=base+0xd190 || (u64)api->point!=base+0x6220) return -1;
    const struct boot_info *s=(const void *)(base+0x120f0);
    if (s->image_base!=base || s->image_size<0x2f9000+440*4096 ||
        s->map_step<40 || s->map_step%8 || !s->descriptors ||
        (u64)s->map_step*s->descriptors>256*1024) return -1;
    struct findings *r=&result;
    if (api->config(0)==0xa36d8086 && api->config(0x300)==0xa3708086 &&
        api->config(0x308)==0x02800010 && api->config(0x32c)==0x15521a56) r->board=1;
    else if (api->config(0)==0x000d1b36) r->board=2;
    else return -1;
    r->usb_pages=*(volatile const u32 *)(base+0x2e7064);
    if (r->usb_pages<=64) r->staging_bytes=(440-64)*4096;
    if (r->board==1) {
        u32 status=api->config(0x304), bar=api->config(0x310);
        r->command=status&7;
        u32 cap=status&0x100000 ? api->config(0x334)&255 : 0;
        for (int i=0; i<48 && cap>=64 && cap<=248 && !(cap&3); i++) {
            u32 item=api->config(0x300+cap);
            if ((item&255)==1) { r->power=1+(api->config(0x304+cap)&3); break; }
            cap=(item>>8)&255;
        }
        r->bar_flags=bar&15;
        r->aperture=aperture(s,base,bar);
        if ((status&2) && r->power==1 && r->aperture &&
            (r->bar_flags==0 || (r->bar_flags==4 && !api->config(0x314)))) {
            volatile const u32 *csr=(const void *)(u64)(bar&~15u);
            r->revision=csr[0x28/4];
            if (r->revision && r->revision!=~0u) {
                r->radio=csr[0x9c/4];
                r->reset=csr[0x20/4];
                r->control=csr[0x24/4];
                r->sampled=1;
            }
        }
    }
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
            for (u32 k=0;k<size;k++) sum+=p[j+k];
            if (sum) continue;
            found=p+j;
            r->tables++;
            len=size;
        }
    }
    if (r->tables==1 && dmar(r,found,len)) r->malformed=1;
    return 0;
}

int positron(struct service *api,u32 op,u32 page,u8 *dst,u32 n) {
    if (op==START) return scan(api);
    if (op==ACTION) return -1;
    if (op!=REPORT) return 0;
    if (page==14 && n>=4) { put(dst,14); put(dst+2,0); return 4; }
    if (page!=24 || n<sizeof(result)) return -1;
    copy(dst,(const u8 *)&result,sizeof(result));
    return sizeof(result);
}
