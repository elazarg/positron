/* db35776 publishes only scratch[0..usb_caps.count) to xHCI. Never
 * touch published buffers. No DMA, framebuffer reads or device remaps. */
enum { LEFT=13, TOP=53, WIDTH=616, HEIGHT=314, PIXELS=WIDTH*HEIGHT,
       FIRST_PAGE=440, USB_SCRATCH=0x2f9000, PAGES=1023 };
_Static_assert(3*PIXELS*4 <= (PAGES-FIRST_PAGE)*4096,"panel storage");
static u32 *map_pixels, *stats_pixels, *front, *target;
static u32 flips, changed, flip_us, map_us, stats_us;

static int panels(u64 base) {
    if (screen->image_size<USB_SCRATCH+PAGES*4096 ||
        *(volatile u32 *)(base+0x2e7064)>FIRST_PAGE ||
        (screen->framebuffer&7) || (screen->stride&1)) return -1;
    map_pixels=(u32 *)(base+USB_SCRATCH+FIRST_PAGE*4096);
    stats_pixels=map_pixels+PIXELS;
    front=stats_pixels+PIXELS;
    target=0;
    flips=changed=flip_us=map_us=stats_us=0;
    return 0;
}
static void tile(int x,int y,int w,int h) {
    int right=x+w-LEFT,bottom=y+h-TOP;
    x=x<LEFT ? 0 : x-LEFT;
    y=y<TOP ? 0 : y-TOP;
    if (right>WIDTH) right=WIDTH;
    if (bottom>HEIGHT) bottom=HEIGHT;
    for (int j=y;j<bottom;j++)
        for (int i=x;i<right;i++) target[j*WIDTH+i]=ink;
}
static void pixel_pair(volatile u32 *p,u32 value) {
    *(volatile u64 *)p=value|((u64)value<<32);
}
static u32 present(const u32 *source) {
    u32 changes=0;
    for (int y=0;y<HEIGHT;y++) {
        volatile u32 *row=(volatile u32 *)screen->framebuffer+
            (40+2*(TOP+y))*screen->stride+2*LEFT;
        for (int x=0;x<WIDTH;x++) {
            int at=y*WIDTH+x;
            u32 next=source[at];
            if (front[at]==next) continue;
            front[at]=next;
            pixel_pair(row+2*x,next);
            pixel_pair(row+2*x+screen->stride,next);
            changes++;
        }
    }
    __asm__ volatile("sfence" ::: "memory");
    return changes;
}
