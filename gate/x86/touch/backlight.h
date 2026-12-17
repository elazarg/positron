/* One Coffee Lake-H display with Cannon Point PWM controller 0.
 * Probe on explicit request. Only the existing duty cycle may change. */
static struct {
    u32 gpu, pch, stage, control, period, saved, duty, asleep, idle, wakes;
} light;
static volatile u32 *pwm;
static u64 activity;

static int pwm_ready(volatile u32 *regs) {
    light.stage=4;
    light.control=regs[0];
    light.period=regs[1];
    light.duty=regs[2];
    if ((light.control&~(1u<<29))!=0x80000000u ||
        !light.period || light.period>0xffffff || !light.duty || light.duty>light.period) return 0;
    light.stage=5;
    pwm=regs;
    return 1;
}
static int panel_probe(struct service *api) {
    if (light.asleep || light.idle) return 0;
    /* The original receiver's PCI accessor indexes from 00:14.0. */
    u32 gpu=0x1000u-0xa000u;
    light.gpu=api->config(gpu);
    light.pch=api->config(0x5800);
    light.stage=1;
    pwm=0;
    if (light.gpu!=0x3e9b8086 || (light.pch&0xff80ffff)!=0xa3008086) return 0;
    light.stage=2;
    if (!(api->config(gpu+4)&2) || api->config(gpu+8)>>8!=0x030000) return 0;
    u32 base=api->config(gpu+16), aperture=api->config(gpu+24)&~15u;
    if ((base&0xffffff)!=4 || base<0x80000000u || api->config(gpu+20)) return 0;
    light.stage=3;
    if (!aperture || api->config(gpu+28) || screen->framebuffer-aperture>=0x10000000u) return 0;
    return pwm_ready((volatile u32 *)(u64)((base&~15u)+0xc8250));
}
static int wake(void) {
    activity=ticks();
    if (!light.asleep) return 0;
    /* A different component may already have restored brightness. */
    if (!pwm[2]) pwm[2]=light.saved;
    light.duty=pwm[2];
    if (light.duty) { light.asleep=0; light.wakes++; }
    return 1;
}
static int sleep_panel(void) {
    if (!pwm || light.asleep || pwm[0]!=light.control || pwm[1]!=light.period ||
        !pwm[2] || pwm[2]>light.period) return -1;
    light.saved=pwm[2];
    pwm[2]=0;
    light.duty=pwm[2];
    if (light.duty) { pwm[2]=light.saved; light.duty=pwm[2]; return -1; }
    light.asleep=1;
    return 0;
}
