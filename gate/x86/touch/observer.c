/* Signed dashboard runtime for the verified db35776 receiver. This release
 * borrows its immutable boot_info and font. No address comes from the wire. */
#include "pad.h"
extern u32 dw_transfer(volatile u32 *,u32 *,u32,u8 *);
static const struct boot_info *screen;
static const u8 *font;
static u32 ink, count, online, shown;
static const volatile struct diagnostics *link;
static u64 last;
static u32 pad[14], taps, clicks, usb_presses;
static u8 previous[3], hid[30];
static volatile u32 *bar;

#include "panels.h"

static void line(int x,int y,int a,int b) {
    int dx=__builtin_abs(a-x),dy=-__builtin_abs(b-y), err=dx+dy;
    for (;;) {
        rect(x,y,1,1);
        if (x==a && y==b) break;
        int e=err*2;
        if (e>=dy) { err+=dy; x+=x<a ? 1 : -1; }
        if (e<=dx) { err+=dx; y+=y<b ? 1 : -1; }
    }
}
static void circle(int x,int y,int r) {
    int a=r,b=0,d=1-r;
    while (b<=a) {
        for (int i=-1;i<=1;i+=2) for (int j=-1;j<=1;j+=2) {
            rect(x+i*a,y+j*b,1,1);
            rect(x+i*b,y+j*a,1,1);
        }
        if (d<0) d+=2*b+3;
        else { d+=2*(b-a)+5; a--; }
        b++;
    }
}
#include "fields.h"
#include "performance.h"

static int draw(u8 *p,u32 n,int paint) {
    u32 commands=0;
    u64 area=0;
    while (n) {
        if (n<9) return -1;
        u32 kind=p[0], size=kind>=128 ? 9+kind-128 : 12;
        if (size>n) return -1;
        if (paint) color(p[1]<<16 | p[2]<<8 | p[3]);
        int x=(short)word(p+4), y=(short)word(p+6);
        if (kind>=128) {
            u32 k=p[8];
            if (!k || k>6) return -1;
            area+=(size-9)*35*k*k;
            for (u32 i=9; i<size; i++,x+=6*k) {
                if (p[i]<32 || p[i]>126) return -1;
                if (paint) for (u32 a=0; a<7; a++) for (u32 b=0; b<5; b++)
                    if (font[p[i]*7+a] & (16>>b)) rect(x+b*k,y+a*k,k,k);
            }
        } else {
            int a=(short)word(p+8), b=(short)word(p+10);
            if (__builtin_abs(x)>2048 || __builtin_abs(y)>2048 ||
                __builtin_abs(a)>2048 || __builtin_abs(b)>2048) return -1;
            if (kind==0 && a>0 && b>0) { area+=a*b; if (paint) rect(x,y,a,b); }
            else if (kind==1) { area+=4097; if (paint) line(x,y,a,b); }
            else if (kind==2 && a>=0) { area+=8*(a+1); if (paint) circle(x,y,a); }
            else return -1;
        }
        if (area>4000000) return -1;
        commands++;
        p+=size;
        n-=size;
    }
    return commands;
}

#include "backlight.h"
#include "focus.h"
#include "precision.h"

static void sample(void) {
    u8 input[64];
    u32 commands[65];
    commands[0]=0x2c;
    for (u32 i=1;i<=64;i++) commands[i]=i==64 ? 0x300 : 0x100;
    pad[7]++;
    if ((pad[1]=dw_transfer(bar,commands,64,input))) { cancel(); reset_contact(); pad[6]=pad[0]=0; cursor(0); return; }
    if (word(input)==32 && input[2]==3) {
        precise_reports++;
        if (!contact.button && (input[31]&1)) clicks++;
        precise(input,ticks(),perf.tsc_khz);
        return;
    }
    if (word(input)!=6 || input[2]!=2) return;
    u8 *p=input+3;
    if (previous[0]==p[0] && previous[1]==p[1] && previous[2]==p[2]) return;
    copy(previous,p,3);
    pad_move((signed char)p[1],(signed char)p[2],p[0]&3,0);
}

static void connection(void) {
    u32 active = link->phase[0]=='O' ? 1 : 2;
    if (online==active) return;
    online=active;
    if (focus.pin==1) trace_panel(1);
    color(0x0a2030);
    rect(813,13,130,23);
    u32 tone=active==1 ? GREEN : BLUE;
    label(836,21,tone,active==1 ? "ONLINE" : "IDLE");
    color(tone);
    rect(820,22,6,6);
    if (!fields[SECOND][0]) {
        color(active==1 ? GREEN : BLUE);
        rect(660,358,5,5);
        label(671,357,active==1 ? GREEN : BLUE,"CONTROLLER");
        cells(660,372,2,WHITE,active==1 ? "CONNECTED" : "READY TO CONNECT",22);
        cells(660,395,1,SUB,active==1 ? "BLUETOOTH / LIVE UPDATES" : "USE YOUR PAIRED COMPUTER",44);
    }
}

/* The displayed scene lives in the pixel cache and the field table.
 * No reader depends on the command buffer after a completed repaint. */
static u8 *scene;
static u32 bytes, expected, graphics, received, total, frames;
static void stats(int first) {
    target=stats_pixels;
    performance(first);
    target=0;
}
static void flip(void) {
    u64 t=ticks();
    cancel();
    contact.candidate=0;
    cursor(1);
    perf.page^=1;
    if (perf.page) stats(1);
    changed=present(perf.page ? stats_pixels : selected_map());
    view_switch();
    next_hint();
    cursor(0);
    flips++;
    flip_us=(ticks()-t)*1000/perf.tsc_khz;
    if (perf.page) stats_us=flip_us; else map_us=flip_us;
}
static void repaint(void) {
    u64 start=ticks();
    colors=0;
    color(0);
    /* A valid partial scene can omit the normal opaque background. */
    if (scene[0] || word(scene+4) || word(scene+6) ||
        word(scene+8)!=CANVAS_W || word(scene+10)!=CANVAS_H) rect(0,0,CANVAS_W,CANVAS_H);
    target=map_pixels;
    for (int j=0;j<PIXELS;j++) map_pixels[j]=0;
    draw(scene,bytes,1);
    target=0;
    draw(scene,bytes,1);
    for (int j=0;j<ROWS;j++) if (fields[j][0]) paint_field(j);
    online=0;
    connection();
    cancel();
    contact.candidate=0;
    input_view=~0u;
    trace_panel(1);
    view_switch();
    if (!fields[LOG][0]) activity_panel(0);
    if (perf.page) { stats(1); present(stats_pixels); }
    cursor(0);
    perf.graphics_us=(ticks()-start)*1000/perf.tsc_khz;
}
static int update_screen(u32 i,u8 *p,u32 n) {
    u8 *next=scene;
    if (i==9 && shown && n && n<=128 && !text_batch(p,n,0)) {
        text_batch(p,n,1);
        edits++;
        return 0;
    }
    if (i==10 && n==6 && word(p) && word(p)<=word(p+4) && word(p+4)<=CAPACITY) {
        graphics=word(p);
        expected=word(p+2);
        total=word(p+4);
        received=0;
        return 0;
    }
    if (i==256+received && n && n<=128 && n<=total-received) {
        copy(next+received,p,n);
        received+=n;
        return 0;
    }
    if (i!=11 || n || !total || received!=total ||
        draw(next,graphics,0)!=(int)expected || text_batch(next+graphics,total-graphics,0)) return -1;
    bytes=graphics;
    count+=expected;
    frames++;
    shown=1;
    for (int j=0;j<ROWS;j++) fields[j][0]=0;
    text_batch(next+graphics,total-graphics,2);
    received=total=0;
    repaint();
    return 0;
}

#include "pointers.h"

int positron(struct service *api,u32 op,u32 i,u8 *data,u32 n) {
    const u32 generation=POS_VERSION;
    if (op==START) {
        /* Linker map from the byte-identical installed image. Check two
         * independent symbols and the loader's self-reported image base. */
        u64 base=(u64)api->hardware-0x2dc9b8;
        if (base+0x6220!=(u64)api->point) return -1;
        screen=(const struct boot_info *)(base+0x120f0);
        if (screen->image_base!=base || screen->width!=1920 || screen->height!=1080 ||
            screen->stride<1920 || !screen->framebuffer || screen->format>1) return -1;
        link=(const volatile struct diagnostics *)(base+0x12068);
        font=(const u8 *)(base+0x110f0);
        pad[0]=pad[1]=pad[3]=pad[6]=pad[7]=pad[12]=count=0;
        if (!api->clock || panels(base)) return -1;
        scene=cache->upload;
        wake();
        if (light.asleep) return -1;
        light=(__typeof__(light)){0};
        pwm=0;
        base_address=base;
        shown=0;
        stop_input();
        usb_buttons=usb_presses=taps=clicks=precise_reports=mode_error=requested_mode=tap_until=0;
        reset_contact();
        detect(api->clock);
        epoch=ticks();
        reset_focus();
        pad[4]=320;
        pad[5]=252;
        shown=received=total=presses=frames=edits=perf.page=0;
    } else if (op==TICK && shown) {
        u64 now=ticks();
        if (light.idle && !light.asleep && now-activity>=api->clock*300000 &&
            !usb_buttons && !pad[6] && !contact.finger && sleep_panel()) light.idle=0;
        u32 windows=perf.windows;
        meter(now,api->clock);
        if (windows!=perf.windows) {
            if (perf.page) { stats(0); present(stats_pixels); }
            trace_sample(now);
        } else if (focus.pin && now-age_drawn>=api->clock*250) trace_age(now);
        if (tap_until && now>=tap_until) {
            tap_until=0;
            cursor(0);
        }
        input_tick(now,api->clock);
        if (now-last>=api->clock*8) {
            last=now;
            if (pad[0]) {
                u64 start=ticks();
                sample();
                u64 elapsed=ticks()-start;
                sum_time+=elapsed;
                if (elapsed>peak_time) peak_time=elapsed;
            }
            connection();
        }
    } else if (op==KEY && wake()) return 0;
    else if (op==PAUSE) {
        light.idle=0;
        wake();
        cancel();
        reset_contact();
        cursor(1);
        shown=pad[0]=pad[6]=tap_until=pointer_source=0;
        stop_input();
    }
    else if (op==KEY && shown && i==9) {
        flip();
    } else if (op==KEY && shown) {
        if (i>='0' && i<='8') { contact.candidate=0; pick(i-'0'); }
        if ((i=='m' || i=='M') && retryable()) start_mouse();
        if ((i=='p' || i=='P') && chart(focus.pin)) {
            contact.candidate=0;
            hold_trace();
        }
    } else if (op==KEY && !pad[0]) api->type(i);
    else if (op==ACTION) {
        if (i==16 && n==1) {
            if (*data==0) { light.idle=0; wake(); return light.asleep ? -1 : 0; }
            if (*data==1) { panel_probe(api); return 0; }
            if (*data!=2 || usb_buttons || pad[6] || contact.finger || sleep_panel()) return -1;
            cancel();
            contact.candidate=0;
            light.idle=1;
            return 0;
        }
        if (i==12 && !n && shown && retryable()) { start_mouse(); return 0; }
        if (i==13 && !n) { stop_input(); return 0; }
        if (i==14 && !n && shown) { flip(); return 0; }
        if (i==15 && n==1 && pad[12] && (*data==0 || *data==3)) {
            cancel();
            reset_contact();
            if (pad[6] || tap_until) pad_move(0,0,0,0);
            previous[0]=previous[1]=previous[2]=0;
            requested_mode=*data;
            mode_error=pad_mode(*data);
            if (!mode_error) { pad[1]=0; pad[0]=4; }
            return 0;
        }
        if (i>=9) return update_screen(i,data,n);
        if (i==0 && !n) { cancel(); reset_contact(); pad[6]=pad[0]=0; cursor(0); return 0; }
        if (i!=8 || n!=30 || word(data)!=30 || word(data+20)!=0x06cb || word(data+22)!=0xcd41 ||
            word(data+10)!=64 || word(data+16)!=0x22 || word(data+18)!=0x23 || api->config(0x900)!=0xa3698086 || !(api->config(0x904)&2) ||
            api->config(0x910)!=0xfe022004 || api->config(0x914)) return -1;
        bar=(volatile u32 *)0xfe022000ULL;
        if (bar[0xfc/4]!=0x44570140) return -1;
        copy(hid,data,30);
        pad[8]=pad[12]=1;
        pad[9]=0x2c;
        pad[0]=4;
        cursor(0);
    } else if (op==REPORT) {
        if (i==14) { copy(data,(const u8 *)&generation,4); return 4; }
        if (i==16) { copy(data,(u8 *)&count,4); return 4; }
        if (i==18) { copy(data,(u8 *)device,16); return 16; }
        if (i==21) {
            if (pwm) light.duty=pwm[2];
            copy(data,(u8 *)&light,sizeof(light));
            return sizeof(light);
        }
        if (i==20) {
            u32 results[]={focus.pin,focus.held,focus.commits,focus.cancellations,
                focus.samples,focus.last_us,focus.peak_us,focus.slow,age_ms(ticks()),
                trace[focus.pin][4],usb_presses};
            copy(data,(u8 *)results,sizeof(results));
            return sizeof(results);
        }
        if (i==19) {
            u32 details[]={flips,changed,flip_us,map_us,stats_us,requested_mode,mode_error,precise_reports,taps,clicks};
            copy(data,(u8 *)details,sizeof(details));
            return sizeof(details);
        }
        if (i==17) {
            u32 summary[]={0x38534956,frames,edits,received};
            copy(data,(u8 *)summary,sizeof(summary));
            copy(data+sizeof(summary),(u8 *)&perf,sizeof(perf));
            return sizeof(summary)+sizeof(perf);
        }
        if (i==3 && pad[12]) { copy(data,hid,30); return 30; }
        if (i!=2) return -1;
        copy(data,(u8 *)api->hardware,sizeof(info));
        copy(data+sizeof(info),(u8 *)pad,sizeof(pad));
        return sizeof(info)+sizeof(pad);
    }
    return 0;
}
