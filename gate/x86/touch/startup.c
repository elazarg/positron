/* Compiled with the measured receiver. Keep additional code and read-only
 * packages outside the address range used by the dashboard and USB driver. */
#include "session.c"
#pragma code_seg(".startup")
extern const u8 driver[], workspace[], layout[], with_pad[], thinkpad[], firmware[];
extern void finish_pairing(void);
static u8 descriptor[30];
static u64 pairing;
static runtime *desktop;
static int launched, ready;

static int load(const u8 *image, u32 n, u32 generation) {
    u8 result[BLOCK];
    if (n>LIMIT) return 0;
    copy(stage,image,n);
    live.staged=n;
    int ok=!activate(0) && active(&services,REPORT,14,result,BLOCK)==4 && number(result)==generation;
    live.staged=0;
    if (!ok) revert();
    return ok;
}

static int action(u32 op, const u8 *data, u32 n) {
    return active(&services,ACTION,op,(u8 *)data,n);
}

static int prepare(void) {
    /* Only the two measured Cannon Lake functions and SYNA7DB5. */
    if (info.bus[0]!=0xa3688086 || info.bus[1]!=0xa3698086) return 0;
    u32 i=0;
    while (i<6 && (number(info.names[i])!=0x414e5953 || number(info.names[i]+4)!=0x35424437)) i++;
    if (i==6 || !load(driver,DRIVER_SIZE,6)) return 0;
    live.trial=0;
    u8 probe[]={1,1}, result[BLOCK];
    if (action(2,probe,2) || active(&services,REPORT,3,descriptor,30)!=30 ||
        number(descriptor+20)!=0xcd4106cb || word(descriptor+10)!=64 ||
        word(descriptor+16)!=0x22 || word(descriptor+18)!=0x23) return 0;
    for (i=3;i<=4;i++) {
        if (action(i,0,0) || active(&services,REPORT,2,result,BLOCK)!=128 || number(result+76)) return 0;
        wait_ticks(ms(250));
    }
    return 1;
}

/* Use the measured boot_info and USB scratch offsets checked by the linker
 * map. Keep the physical stride and center the logical 1080-row viewport.
 * Only the 9560 profile seeds a cache. Pages 435 onward belong to paging,
 * calibration, and the dashboard. This never starts the radio. */
_Static_assert(FIRMWARE_SIZE<=(435-64)*4096,"firmware cache");
static void profile(u64 base) {
    struct boot_info *screen=(void *)(base+0x120f0);
    if (health.product==0x33) {
        if (screen->width==1920 && screen->height==1200) {
            screen->framebuffer+=60ull*screen->stride*4;
            screen->height=1080;
        }
    } else if (health.product==0xaaa && usb_caps.count<=64)
        copy((void *)(base+0x2f9000+64*4096),firmware,FIRMWARE_SIZE);
}

static int draw(void) {
    u8 mode=3;
    int pad=ready && !action(8,descriptor,30);
    if (pad) action(15,&mode,1);
    const u8 *scene=pad ? with_pad : layout;
    u32 size=(pad ? WITH_PAD_SIZE : LAYOUT_SIZE)-6;
    if (health.product==0x33) {
        scene=thinkpad;
        size=THINKPAD_SIZE-6;
    }
    if (action(10,scene,6)) return 0;
    for (u32 i=0;i<size;i+=BLOCK) {
        u32 n=size-i;
        if (action(256+i,scene+6+i,n<BLOCK ? n : BLOCK)) return 0;
    }
    if (action(11,0,0)) return 0;
    finish_pairing();
    if (pad) action(12,0,0);
    return 1;
}

/* The first keyboard turn follows USB startup and advertising. F2 rekeys
 * through the receiver as usual. Never resume over local takeover or a
 * newer release. Only confirm the dashboard after a complete frame. */
int desktop_step(void) {
    if (keyboard_step()) {
        pairing=ticks();
        return 1;
    }
    if (local_only || live.trial || live.staged) return 0;
    if (!launched) {
        launched=1;
        if (!live.enabled || live.generation!=1) return 0;
        profile((u64)&info-0x2dc9b8);
        ready=health.product!=0x33 && prepare();
        if (!load(workspace,WORKSPACE_SIZE,13)) return 0;
        if (!draw()) { revert(); return 0; }
        live.trial=0;
        desktop=active;
        pairing=0;
    } else if (pairing && active==desktop && live.generation==13 &&
               (health.phase[0]=='O' || ticks()-pairing>=ms(30000))) {
        pairing=0;
        draw();
    }
    return 0;
}
