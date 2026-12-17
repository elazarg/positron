/* Exercise the production input, painting and scoring hooks in host memory.
 * No real I/O. The font and the packed generation 13 scene arrive on stdin. */
#define POS_VERSION 13
#include "touch/workspace.c"
#include <assert.h>
#include <stdio.h>
#include <string.h>
static u32 fb[1080][1920], image[(USB_SCRATCH+PAGES*4096)/4];
static struct boot_info mock;
static struct diagnostics status;
static u8 glyphs[128*7];
static int detach;
static u32 next_report;
static u8 typed;
static void console(u8 c) { typed=c; }
static struct service api={.clock=2500000,.type=console};

u32 wired(u64 base,u32 op,u32 *state) {
    if (!op) { state[0]=0; return 0; }
    if (op==1) { state[0]=1; return 0; }
    assert(op==2);
    if (detach) { state[0]=11; return 0; }
    state[3]++;
    return (1u<<31) | next_report;
}
u32 dw_transfer(volatile u32 *unused,u32 *cmd,u32 n,u8 *out) { return 7; }
static void key(char c) {
    assert(!positron(&api,KEY,c,0,0));
}
static void locate(u32 x,u32 y) {
    cursor(1);
    pad[4]=x;
    pad[5]=y;
    cursor(0);
}
static void report(u32 buttons) {
    next_report=buttons;
    input_tick(next_input+api.clock*4,api.clock);
}
static void check_pixels(void) {
    cursor(1);
    for (int y=0;y<HEIGHT;y++) for (int x=0;x<WIDTH;x++)
        for (int j=0;j<2;j++) for (int i=0;i<2;i++)
            assert(fb[40+2*(TOP+y)+j][2*(LEFT+x)+i]==front[y*WIDTH+x]);
    cursor(0);
}
static void tick_window(void) {
    perf.interval_ms=1000;
    perf.calls_s=30000+focus.samples*22000;
    perf.polls_s=sampled=64;
    perf.mean_us=400;
    trace_sample(ticks());
}
static u32 fake_config(u32 index) {
    assert(index==0x5800 || index==0xffff7000U);
    return index==0x5800 ? 0xa30d8086 : 0xffff8086;
}
static void backlight_test(void) {
    u32 regs[]={0x80000000,120000,63111};
    api.config=fake_config;
    assert(!panel_probe(&api) && !pwm && sleep_panel());
    regs[0]=0;
    assert(!pwm_ready(regs));
    regs[0]=0x80000000;
    regs[1]=30000;
    assert(!pwm_ready(regs));
    regs[1]=120000;
    assert(pwm_ready(regs));
    regs[1]++;
    assert(sleep_panel() && regs[2]==63111);
    regs[1]--;
    u8 sleep=2,off=0;
    assert(!positron(&api,ACTION,16,&sleep,1));
    assert(light.idle && light.asleep && !regs[2] && light.saved==63111);
    assert(positron(&api,ACTION,16,&sleep,1)<0 && light.saved==63111);
    key('1');
    assert(!focus.pin && !light.asleep && light.wakes==1 && regs[2]==63111);
    /* A held button vetoes idle sleep. A new active tick may sleep
     * afterwards and a status report must leave the panel dark. */
    activity=ticks()-api.clock*300001;
    last=next_input=ticks();
    pad[6]=1;
    assert(!positron(&api,TICK,0,0,0));
    assert(!light.asleep && regs[2]==63111);
    pad[6]=0;
    assert(!positron(&api,TICK,0,0,0));
    assert(light.asleep && !regs[2]);
    u32 readout[10];
    assert(positron(&api,REPORT,21,(u8 *)readout,0)==40);
    assert(!readout[6] && readout[7] && readout[8] && !regs[2]);
    key('2');
    assert(!focus.pin && !light.asleep && regs[2]==63111);
    locate(60,130);
    assert(!sleep_panel());
    pad_move(0,0,0,1);
    assert(!focus.commits && !light.asleep && regs[2]==63111);
    assert(!sleep_panel());
    report(1);
    report(0);
    assert(!focus.commits && !light.asleep && regs[2]==63111);
    assert(!sleep_panel());
    regs[2]=12345;
    assert(!positron(&api,ACTION,16,&off,1));
    assert(!light.idle && !light.asleep && regs[2]==12345);
    assert(regs[0]==0x80000000 && regs[1]==120000);
    pwm=0;
    light=(__typeof__(light)){0};
    cursor(1);
    pointer_source=0;
}
static void setup(void) {
    mock.framebuffer=(u64)fb;
    mock.stride=1920;
    mock.format=1;
    mock.image_size=sizeof(image);
    screen=&mock;
    assert(!panels((u64)image));
    wifi=(void *)((u8 *)(front+PIXELS)+CAPACITY);
    link=&status;
    status.phase[0]='O';
    detect(api.clock);
    reset_focus();
    pad[0]=4;
    device[0]=2;
    assert(fread(glyphs,1,sizeof(glyphs),stdin)==sizeof(glyphs));
    font=glyphs;
    u8 header[6];
    assert(fread(header,1,6,stdin)==6);
    assert(!update_screen(10,header,6));
    u8 body[128];
    for (u32 i=0;i<total;i+=128) {
        u32 n=total-i<128 ? total-i : 128;
        assert(fread(body,1,n,stdin)==n);
        assert(!update_screen(256+i,body,n));
    }
    assert(!positron(&api,ACTION,11,0,0));
    for (int i=0;i<5;i++) tick_window();
}
int main(int argc,char **argv) {
    setup();
    backlight_test();
    for (int x=0;x<960;x++) for (int y=0;y<520;y++) {
        int want=0;
        for (int k=0;k<8;k++) {
            int left=k<4 ? 23 : 487, top=108+(k%4)*51;
            if (x>=left && x<left+133 && y>=top && y<top+44) want=k+1;
        }
        assert(hit(x,y)==want);
    }
    locate(80,170);
    report(1);
    report(1);
    assert(focus.armed==2 && !focus.pin);
    report(0);
    report(0);
    assert(focus.pin==2 && focus.commits==1);
    if (argc==2) {
        FILE *shot=fopen(argv[1],"wb");
        assert(shot);
        fprintf(shot,"P6\n1920 1080\n255\n");
        for (int y=0;y<1080;y++) for (int x=0;x<1920;x++) {
            u32 v=fb[y][x];
            fputc(v>>16,shot); fputc(v>>8,shot); fputc(v,shot);
        }
        fclose(shot);
    }
    check_pixels();
    /* Edge clamps must protect the cached pixel read under the cursor. */
    move(1,-4096,-4096,0,0);
    assert(pad[4]==LEFT+4 && pad[5]==TOP+4);
    move(1,4096,4096,0,0);
    assert(pad[4]==LEFT+WIDTH-5 && pad[5]==TOP+HEIGHT-5);
    check_pixels();
    locate(80,170);
    report(1);
    report(50<<16 | 1);
    report((206<<16) | 1);
    report(0);
    assert(!focus.armed && focus.cancellations==1 && focus.commits==1);
    report(1);
    pad_move(1,0,0,0);
    report(0);
    assert(focus.cancellations==2 && focus.commits==1);
    report(1);
    key(9);
    report(0);
    key(9);
    assert(focus.pin==2 && focus.cancellations==3 && focus.commits==1);
    check_pixels();
    report(1);
    detach=1;
    report(0);
    assert(focus.pin==2 && focus.cancellations==4 && !usb_buttons);
    assert(!focus.armed && !pointer_source);
    check_pixels();
    /* A fresh precision tap is a new input. A physical click fires on release. */
    locate(530,270);
    u8 frame[32]={32,0,3,3};
    frame[30]=1;
    precise(frame,100,1);
    device[0]=2;
    detach=0;
    report(0);
    frame[3]=0;
    precise(frame,200,1);
    precise(frame,200,1);
    assert(focus.pin==8 && taps==1 && focus.commits==2);
    frame[31]=1;
    precise(frame,300,1);
    assert(focus.commits==2 && focus.armed==8);
    report(0);
    assert(focus.armed==8);
    frame[31]=0;
    precise(frame,500,1);
    assert(focus.commits==3 && !focus.armed);
    /* An I2C fault does not release a click into the selected target. */
    pad_move(0,0,1,0);
    sample();
    assert(!focus.armed && !pad[6] && !pad[0]);
    assert(focus.cancellations==5 && focus.commits==3);
    detach=1;
    report(0);
    tick_window();
    assert(trace[3][4]==GAP && trace[7][4]==GAP && trace[8][4]==GAP);
    /* A change of source also clears a held USB button after pad movement. */
    detach=0;
    device[0]=2;
    report(1);
    pad_move(1,0,0,0);
    detach=1;
    report(0);
    assert(!usb_buttons && !focus.armed && focus.commits==3);
    key('2');
    key('p');
    u64 born=stamp[2];
    u32 last=trace[2][4];
    tick_window();
    assert(focus.held && stamp[2]==born && trace[2][4]==last);
    assert(age_ms(born+3000*api.clock)==3000);
    key(9);
    key(9);
    assert(focus.pin==2 && focus.held);
    key('P');
    assert(!focus.held && age_ms(ticks())==GAP);
    tick_window();
    assert(trace[2][3]==GAP && trace[2][4]!=GAP);
    /* Invalid and partial uploads cannot affect either retained surface. */
    u8 header[6]={12,0,1,0,12,0}, body[12]={3};
    assert(!update_screen(10,header,6));
    assert(!update_screen(256,body,6));
    assert(update_screen(11,0,0)<0);
    key(9); key(9);
    assert(!update_screen(262,body+6,6));
    assert(update_screen(11,0,0)<0);
    assert(focus.pin==2 && frames==1);
    check_pixels();
    key('0');
    assert(!focus.pin && !memcmp(front,map_pixels,4*PIXELS));
    key('6'); key('p');
    assert(focus.pin==6 && !focus.held && trace[6][4]==GAP);
    pad_move(0,0,1,0);
    assert(!positron(&api,PAUSE,0,0,0));
    assert(!focus.armed && !shown && typing && !received && !total);
    key('2');
    assert(typed=='2' && focus.pin==6);
    assert(!positron(&api,PAUSE,0,0,0));
    assert(!typing && shown && !pad[0] && device[0]==11);
    check_pixels();
    device[0]=2;
    pad[0]=4;
    key('2'); key('p'); key(9);
    assert(!positron(&api,PAUSE,0,0,0));
    assert(!device[0] && !pad[0] && typing);
    assert(positron(&api,ACTION,14,0,0)<0);
    key('0'); key('p'); key(9);
    assert(typed==9 && perf.page && focus.pin==2 && focus.held);
    assert(!positron(&api,PAUSE,0,0,0));
    assert(device[0]==1 && pad[0]==4 && !typing && perf.page);
    check_pixels();
    key(9);
    check_pixels();
    reset_focus();
    assert(!focus.pin && !focus.commits && !stamp[2] && trace[2][4]==GAP);
    key('6');
    locate(503,181);
    u8 packet[]="NOW OFFLINE\nNEXT CHECK DMA\nDETAIL 01234567890123456789012345678901234567890123"
        "\nLOG 23:59:59 WI-FI PAUSED / OFFLINE";
    assert(!positron(&api,ACTION,17,packet,sizeof(packet)-1));
    assert(!strcmp(wifi->now,"OFFLINE") && strlen(wifi->evidence)==44);
    assert(!strcmp(wifi->utc,"23:59:59") && !strcmp(wifi->state,"PAUSED"));
    check_pixels();
    u32 previous_edits=edits;
    for (int n=0;n<(int)sizeof(packet)-1;n++)
        assert(positron(&api,ACTION,17,packet,n)<0);
    assert(edits==previous_edits);
    u8 report[128];
    assert(positron(&api,REPORT,23,report,sizeof(*wifi)-1)<0);
    assert(positron(&api,REPORT,23,report,sizeof(report))==83);
    assert(!memcmp(report,wifi,83));
    key(9);
    key(9);
    check_pixels();
    return 0;
}
