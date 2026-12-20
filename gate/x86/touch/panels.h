/* The receiver publishes only scratch[0..usb_caps.count) to xHCI.
 * Retain the entire logical surface in RAM. Each scene command uses
 * at most one colour, plus the small fixed set used by local widgets.
 * A palette index preserves all 24 colour bits without framebuffer reads. */
enum { CANVAS_W=960, CANVAS_H=520, CANVAS=CANVAS_W*CANVAS_H,
       LEFT=13, TOP=53, WIDTH=616, HEIGHT=314, PIXELS=WIDTH*HEIGHT,
       CAPACITY=5504, COLORS=1024, FIRST_PAGE=440, USB_SCRATCH=0x2f9000, PAGES=1023 };
struct backing {
    u16 map[PIXELS], stats[PIXELS], clean[CANVAS];
    u32 palette[COLORS];
    u8 drawing[CAPACITY], upload[CAPACITY];
};
_Static_assert(COLORS>CAPACITY/9+32,"scene and local colours");
_Static_assert(sizeof(struct backing)<=(PAGES-FIRST_PAGE)*4096,"dashboard storage");
static struct backing *cache;
static u16 *map_pixels, *stats_pixels, *front, *target, pen;
static u32 colors, dirty, flips, changed, flip_us, map_us, stats_us;

static int panels(u64 base) {
    if (screen->image_size<USB_SCRATCH+PAGES*4096 ||
        *(volatile u32 *)(base+0x2e7064)>FIRST_PAGE ||
        (screen->framebuffer&7) || (screen->stride&1)) return -1;
    cache=(void *)(base+USB_SCRATCH+FIRST_PAGE*4096);
    map_pixels=cache->map;
    stats_pixels=cache->stats;
    front=cache->clean;
    colors=dirty=flips=changed=flip_us=map_us=stats_us=0;
    target=0;
    return 0;
}
static u32 native(u32 c) {
    return screen->format ? c : (c&255)<<16 | (c&0xff00) | c>>16;
}
static void color(u32 c) {
    ink=native(c);
    for (pen=0;pen<colors;pen++) if (cache->palette[pen]==ink) return;
    if (colors<COLORS) cache->palette[colors++]=ink;
    else pen=0;
}
static void pixel(volatile u32 *p,u32 value) {
    u64 pair=value|((u64)value<<32);
    *(volatile u64 *)p=pair;
    *(volatile u64 *)(p+screen->stride)=pair;
}
static volatile u32 *at(int x,int y) {
    return (volatile u32 *)screen->framebuffer+(40+2*y)*screen->stride+2*x;
}
static void rect(int x,int y,int w,int h) {
    if (x<0 || y<0 || w<=0 || h<=0 || x+w>CANVAS_W || y+h>CANVAS_H) return;
    if (target) {
        int right=x+w-LEFT,bottom=y+h-TOP;
        x=x<LEFT ? 0 : x-LEFT;
        y=y<TOP ? 0 : y-TOP;
        if (right>WIDTH) right=WIDTH;
        if (bottom>HEIGHT) bottom=HEIGHT;
        for (int j=y;j<bottom;j++)
            for (int i=x;i<right;i++) target[j*WIDTH+i]=pen;
        return;
    }
    dirty=1;
    for (int j=y;j<y+h;j++) {
        volatile u32 *row=at(x,j);
        for (int i=0;i<w;i++) {
            front[j*CANVAS_W+x+i]=pen;
            pixel(row+2*i,ink);
        }
    }
}
static u32 present(const u16 *source) {
    u32 changes=0;
    for (int y=0;y<HEIGHT;y++) {
        volatile u32 *row=at(LEFT,TOP+y);
        u16 *prev=front+(TOP+y)*CANVAS_W+LEFT;
        for (int x=0;x<WIDTH;x++) {
            u16 next=source[y*WIDTH+x];
            if (prev[x]==next) continue;
            prev[x]=next;
            pixel(row+2*x,cache->palette[next]);
            changes++;
        }
    }
    dirty=1;
    __asm__ volatile("sfence" ::: "memory");
    return changes;
}
