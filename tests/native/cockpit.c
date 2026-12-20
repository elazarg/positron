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
static u32 next_report, start_result=1;
static u8 typed;
static void console(u8 c) { typed=c; }
static struct service api={.clock=2500000,.type=console};

u32 wired(u64 base,u32 op,u32 *state) {
    if (!op) { state[0]=0; return 0; }
    if (op==1) { state[0]=start_result; return 0; }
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
    for (int y=0;y<CANVAS_H;y++) for (int x=0;x<CANVAS_W;x++)
        for (int j=0;j<2;j++) for (int i=0;i<2;i++)
            assert(fb[40+2*y+j][2*x+i]==cache->palette[front[y*CANVAS_W+x]]);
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
    scene=cache->upload;
    wifi=(void *)(cache+1);
    link=&status;
    status.phase[0]='O';
    status.pci[0][0]=0xa36d8086;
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
/* The first 40 rows belong to the keyboard and link. All other pixels
 * must survive pointer movement, local repaint and controller edits. */
static void point_at(u32 x,u32 y) {
    pad_move((int)x-(int)pad[4],(int)y-(int)pad[5],0,0);
    assert(pad[4]==x && pad[5]==y);
    assert(fb[40+2*y][2*x]==native(WHITE));
}
static void tap_at(u32 x,u32 y) {
    point_at(x,y);
    pad_move(0,0,0,1);
    assert(fb[40+2*y][2*x]==native(GREEN));
}
static void counter_visibility(void) {
    /* Compare the rendered surface after changing one device at a time.
     * A stale label on Clear would also differ from the initial overview. */
    static u16 overview[CANVAS], before[CANVAS];
    memcpy(overview,front,sizeof(overview));
    const char views[]={'0','1','3','8','6','0'};
    for (unsigned i=0;i<sizeof(views);i++) {
        key(views[i]);
        for (int usb=0;usb<=1;usb++) {
            memcpy(before,front,sizeof(before));
            if (usb) { device[3]++; usb_presses++; }
            else { perf.polls_s++; taps++; }
            sync_inputs();
            trace_panel(0);
            unsigned changed=0;
            for (int j=0;j<CANVAS;j++) if (before[j]!=front[j]) {
                int x=j%CANVAS_W, y=j/CANVAS_W;
                assert(x>=528 && x<588 && y>=447 && y<465);
                changed++;
            }
            assert(!!changed==(views[i]==(usb ? '3' : '8')));
            check_pixels();
        }
    }
    assert(!memcmp(overview,front,sizeof(overview)));
}
static void desktop_test(void) {
    requested_mode=3;
    key('0');
    assert(!fields[NEXT][0] && !fields[THIRD][0]);
    counter_visibility();
    for (int i=0;i<2;i++) {
        assert(perf.page==(u32)i);
        for (int y=0;y<CANVAS_H;y+=13) {
            point_at(0,y);
            point_at(959,y);
        }
        for (int x=0;x<CANVAS_W;x+=7) {
            point_at(x,0);
            point_at(x,519);
        }
        point_at(959,519);
        point_at(0,0);
        point_at(0,519);
        point_at(959,0);
        key('2');
        check_pixels();
        tap_at(i ? 690 : 840,460);
        check_pixels();
    }
    assert(!perf.page && focus.pin==2);
    tap_at(562,477);
    assert(focus.held);
    tap_at(562,477);
    assert(!focus.held);
    tap_at(473,477);
    assert(!focus.pin);
    point_at(793,455);
    report(1);
    report(0);
    assert(perf.page);
    tap_at(550,74);
    assert(!perf.page);
    /* A drag off a button or across two controls cancels the press. */
    point_at(800,460);
    report(1);
    report((156<<8)|1);
    report(0);
    assert(!perf.page && !focus.armed);
    tap_at(113,229);
    assert(focus.pin==3);
    device[0]=1;
    device[4]=0x14;
    sync_inputs();
    assert(!strcmp(mouse_status(),"MULTIPLE DEVICES") && !retryable());
    assert(!action_at(505,456));
    device[4]=0;
    sync_inputs();
    assert(!strcmp(mouse_status(),"WAITING FOR MOUSE") && retryable());
    device[0]=2;
    device[1]=32;
    sync_inputs();
    assert(!strcmp(mouse_status(),"READY") && !retryable());
    check_pixels();
    detach=1;
    report(0);
    assert(!usb_buttons && device[0]==11 && retry_at);
    detach=0;
    start_result=2;
    input_tick(retry_at,api.clock);
    assert(device[0]==2 && !retry_at);
    /* A reset failure gets one delayed attempt; a manual retry can
     * succeed later without reloading the dashboard. */
    assert(!positron(&api,ACTION,13,0,0));
    start_result=4;
    key('m');
    assert(device[0]==4 && retry_at);
    input_tick(retry_at,api.clock);
    assert(device[0]==4 && !retry_at);
    start_result=2;
    tap_at(505,456);
    assert(device[0]==2 && !retry_at);
    assert(!positron(&api,ACTION,13,0,0));
    start_result=4;
    key('M');
    assert(retry_at);
    assert(!positron(&api,ACTION,13,0,0) && !retry_at);
    start_result=13;
    key('m');
    assert(device[0]==13 && !retry_at && !retryable());
    start_result=2;
    key('M');
    assert(positron(&api,ACTION,12,0,0)<0 && device[0]==13);
    check_pixels();
    device[0]=2;
    key('8');
    point_at(667,92);
    u8 edit[]="NOW WORKING\nNEXT REVIEW COPY\nLOG 15:03:12 CHECK COMPLETE";
    assert(!positron(&api,ACTION,9,edit,sizeof(edit)-1));
    assert(fb[40+2*92][2*667]==native(WHITE));
    check_pixels();
    key('7');
    assert(!strcmp(fields[NEXT],"REVIEW COPY"));
    point_at(815,463);
    report(1);
    u8 alert[]="B3 !NO STORAGE|ATTACH A FOLDER";
    assert(!positron(&api,ACTION,9,alert,sizeof(alert)-1));
    assert(!action_at(815,463));
    report(0);
    assert(!perf.page && !focus.armed);
    key(9);
    key(9);
    check_pixels();
    /* The status strip and reserved storage remain untouched. */
    for (int y=0;y<40;y++) for (int x=0;x<1920;x++) assert(!fb[y][x]);
    assert(!image[(USB_SCRATCH+FIRST_PAGE*4096)/4-1]);
    assert(!image[sizeof(image)/4-1]);
    /* Invalid uploads do not change the colour table of the visible
     * scene. A maximum-length sequence of different colours also fits. */
    u32 before=colors;
    u8 bad[]={0,3,2,1,1,0,1,0,1,0,1,0,0};
    for(int i=0;i<2048;i++) {
        put(bad+1,i);
        assert(draw(bad,sizeof(bad),0)<0);
    }
    assert(colors==before);
    mock.format=0;
    for(int i=0;i<CAPACITY/12;i++) {
        u8 *cmd=scene+12*i;
        copy(cmd,bad,12);
        put(cmd+1,i);
        put(cmd+4,i);
    }
    bytes=12*(CAPACITY/12);
    repaint();
    assert(colors>=CAPACITY/12 && colors<COLORS);
    point_at(958,518);
    check_pixels();
}
int main(int argc,char **argv) {
    setup();
    if (argc==2 && !strcmp(argv[1],"--desktop")) { desktop_test(); return 0; }
    backlight_test();
    for (int x=0;x<960;x++) for (int y=0;y<520;y++) {
        u32 want=0;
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
    assert(pad[4]==0 && pad[5]==0);
    move(1,4096,4096,0,0);
    assert(pad[4]==959 && pad[5]==519);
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
    assert(!focus.pin);
    for (int y=0;y<HEIGHT;y++)
        assert(!memcmp(front+(y+TOP)*CANVAS_W+LEFT,map_pixels+y*WIDTH,WIDTH*sizeof(*front)));
    key('6'); key('p');
    assert(focus.pin==6 && !focus.held && trace[6][4]==GAP);
    pad_move(0,0,1,0);
    assert(!positron(&api,PAUSE,0,0,0));
    assert(!focus.armed && !shown && typing && !received && !total);
    key('2');
    assert(typed=='2' && focus.pin==6);
    assert(!positron(&api,PAUSE,0,0,0));
    assert(!typing && shown && !pad[0] && device[0]==1);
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
