/* One trial for the db35776 receiver. The authenticated operation updates
 * only the decoded START.PIX artwork and its two visible headings in RAM. */
#include "touch/pad.h"
#include "caption_data.h"

static u8 result[32];

static int repair(struct service *api) {
    u64 base=(u64)api->hardware-0x2dc9b8;
    if ((u64)api->point!=base+0x6220) return -1;
    const struct boot_info *s=(const struct boot_info *)(base+0x120f0);
    if (s->image_base!=base || s->image_size<0x2dca00 || s->width!=1920 ||
        s->height!=1080 || !s->framebuffer || s->format>1 ||
        s->stride<1920 || s->stride>4096 || (s->stride&1) || (s->framebuffer&7)) return -1;
    u32 *size=(u32 *)(base+0x62134);
    u8 *art=(u8 *)(base+0x52130);
    void (*hash)(const u8 *,u32,u8 *)=(void *)(base+0x81a0);
    if (*size!=7277*8) return -1;
    hash(art,*size,result);
    for (u32 i=0;i<32;i++) if (result[i]!=source_hash[i]) return -1;

    /* Replace just the 384 CANVAS dots with 120 LOCAL PAD dots.
     * Move the unchanged orbit forward, with destination below source. */
    copy(art+4344*8,caption,sizeof(caption));
    copy(art+4464*8,art+4728*8,(7277-4728)*8);
    *size=7013*8;
    hash(art,*size,result);

    const u8 *font=(const u8 *)(base+0x110f0);
    volatile u64 *fb=(volatile u64 *)s->framebuffer;
    for (u32 side=0;side<2;side++) {
        const char *label=side ? "LOCAL PAD" : "TOUCHPAD / ESC PAUSES";
        u32 width=side ? 54 : 126;
        for (u32 y=0;y<14;y++) for (u32 x=0;x<width;x++) {
            u32 c=0x071521;
            if (y>=4 && y<11 && x%6<5 && (font[label[x/6]*7+y-4]&(16>>(x%6)))) c=0x61ddeb;
            if (!s->format) c=(c>>16)|(c&0xff00)|((c&255)<<16);
            u32 at=(94+164+y)*s->stride+232+side*268+x;
            fb[at]=fb[at+s->stride/2]=c|((u64)c<<32);
        }
    }
    __asm__ volatile("sfence" ::: "memory");
    return 0;
}

int positron(struct service *api,u32 op,u32 page,u8 *dst,u32 n) {
    if (op==START) return repair(api);
    if (op==KEY) api->type(page);
    if (op==ACTION) return -1;
    if (op!=REPORT) return 0;
    if (page==14 && n>=4) { put(dst,2); put(dst+2,0); return 4; }
    if (page!=26 || n<32) return -1;
    copy(dst,result,32);
    return 32;
}
