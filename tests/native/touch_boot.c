#include "startup.c"

static void run(void) {
    launched=ready=finished=mouse=attached=frame=wake=reset=0;
    live.generation=live.enabled=1;
    desktop_step();
    assert(!live.staged && !live.trial);
}
static void profiles(void) {
    static _Alignas(4096) u8 image[0x2f9000+65*4096];
    struct boot_info *s=(void *)(image+0x120f0);
    u8 *cache=image+0x2f9000+64*4096;
    s->width=1920;
    s->height=1200;
    s->stride=2048;
    s->framebuffer=0x10000000;
    health.product=0x33;
    profile((u64)image);
    assert(*cache==0 && s->height==1080 && s->stride==2048);
    assert(s->framebuffer==0x10000000+60*2048*4);
    profile((u64)image);
    assert(s->framebuffer==0x10000000+60*2048*4);
    s->height=1050;
    profile((u64)image);
    assert(s->height==1050 && *cache==0);
    s->height=1200;
    health.product=0xaaa;
    usb_caps.count=65;
    profile((u64)image);
    assert(*cache==0 && s->height==1200);
    usb_caps.count=64;
    profile((u64)image);
    assert(!memcmp(cache,firmware,FIRMWARE_SIZE) && !cache[-1] && !cache[FIRMWARE_SIZE]);
    health.product=0;
}
int main(void) {
    profiles();
    info.bus[0]=0xa3688086;
    info.bus[1]=0xa3698086;
#ifdef DESKTOP
    /* V13.1 only tries the wired mouse on the Predator. A missing or
     * rejected I2C pad may change the scene, never the USB decision. */
    usb_caps.count=65; /* no firmware copy into the fake session */
    health.product=0x33;
    assert(draw());
    assert(frame==2 && finished && !mouse && !attached && !wake);
    health.product=0xaaa;
    run();
    assert(!frame && finished && mouse==1 && !attached && !wake);
    memcpy(info.names[5],"SYNA7DB5",8);
    wrong_product=1;
    run();
    assert(!frame && finished && mouse==1 && !attached && !wake);
    wrong_product=0;
    reset_error=1;
    run();
    assert(!frame && finished && mouse==1 && !attached && wake && reset);
#else
    run();
    assert(live.generation==DASHBOARD && !wake && !frame && finished);
    memcpy(info.names[5],"SYNA7DB5",8);
    wrong_product=1;
    run();
    assert(!wake && !reset && !mouse && !attached && !frame && finished);
    wrong_product=0;
    wake_error=1;
    run();
    assert(wake && !reset && !attached && !mouse && finished);
    wake_error=0;
    reset_error=1;
    run();
    assert(wake && reset && !attached && !mouse && !frame && finished);
#endif
    reset_error=0;
    run();
    assert(wake && reset && attached && mouse && frame && finished && live.generation==DASHBOARD);
    desktop_step();
    assert(mouse==1 && finished==1);
    rejected_frame=1;
    run();
    assert(!mouse && !finished && live.generation!=DASHBOARD);
    return 0;
}
