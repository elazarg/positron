/* Signed dashboard runtime for the verified db35776 receiver. This release
 * borrows its immutable boot_info and font. No address comes from the wire. */
#include "pad.h"
extern u32 dw_transfer(volatile u32 *,u32 *,u32,u8 *);
static const struct boot_info *screen;
static const u8 *font;
static u32 ink, count, online, shown;
static const volatile struct diagnostics *link;
static u64 last;
static u32 pad[14];
static u8 previous[3], hid[30];
static volatile u32 *bar;

static void color(u32 c) {
    ink = screen->format ? c : (c&255)<<16 | (c&0xff00) | c>>16;
}
static void rect(int x,int y,int w,int h) {
    if (x<0 || y<0 || w<=0 || h<=0 || x+w>960 || y+h>520) return;
    volatile u32 *p = (volatile u32 *)screen->framebuffer + (40+2*y)*screen->stride + 2*x;
    for (int j=0; j<2*h; j++,p+=screen->stride)
        for (int i=0; i<2*w; i++) p[i]=ink;
}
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
        color(p[1]<<16 | p[2]<<8 | p[3]);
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

static void cursor(u32 c) {
    if (!shown) return;
    color(c);
    rect(446+pad[4]-3,399+pad[5],7,1);
    rect(446+pad[4],399+pad[5]-3,1,7);
}
static void sample(void) {
    u8 input[64];
    u32 commands[65];
    commands[0]=0x2c;
    for (u32 i=1;i<=64;i++) commands[i]=i==64 ? 0x300 : 0x100;
    pad[7]++;
    if ((pad[1]=dw_transfer(bar,commands,64,input))) { pad[0]=0; return; }
    if (word(input)!=6 || input[2]!=2) return;
    u8 *p=input+3;
    if (previous[0]==p[0] && previous[1]==p[1] && previous[2]==p[2]) return;
    copy(previous,p,3);
    pad[3]++;
    cursor(0x071521);
    int x=pad[4]+(signed char)p[1],y=pad[5]+(signed char)p[2];
    pad[4]=x<4 ? 4 : x>155 ? 155 : x;
    pad[5]=y<4 ? 4 : y>87 ? 87 : y;
    if (!pad[6] && (p[0]&3)) presses++;
    pad[6]=p[0]&3;
    cursor(pad[6] ? 0x60e6ad : 0x61ddeb);
}

static void connection(void) {
    u32 active = link->phase[0]=='O' ? 1 : 2;
    if (online==active) return;
    online=active;
    color(0x0a2030);
    rect(813,13,130,23);
    u8 label[] = {134,0x70,0xf5,0xbf,68,3,21,0,1,'O','N','L','I','N','E'};
    if (active==2) {
        label[1]=0x69; label[2]=0xe2; label[3]=0xf4;
        copy(label+9,(const u8 *)"IDLE  ",6);
    }
    draw(label,sizeof(label),1);
    rect(820,22,6,6);
}

/* Stage a complete replacement without touching the visible scene.
 * Retain the active list so Tab can restore the map without the radio. */
enum { CAPACITY=5504 };
static u8 scenes[2][CAPACITY];
static u32 active, bytes, expected, graphics, received, total, frames;
static void repaint(void) {
    u64 start=ticks();
    draw(scenes[active],bytes,1);
    for (int j=0;j<ROWS;j++) if (fields[j][0]) paint_field(j);
    online=0;
    connection();
    if (pad[0]) {
        cursor(pad[6] ? GREEN : BLUE);
        label(461,496,SUB,"PRESS COUNT");
        if (!fields[THIRD][0]) {
            label(727,470,SUB,"CHANGED");
            label(865,470,SUB,"POLLS");
        }
        for (int j=0;j<3;j++) seen[j]=~0u;
        live_counts();
    }
    perf.graphics_us=(ticks()-start)*1000/perf.tsc_khz;
    if (perf.page) performance(1);
}
static int update_screen(u32 i,u8 *p,u32 n) {
    u8 *next=scenes[active^1];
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
    active^=1;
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

/* Optional, signed, position-independent input extension. The same
 * dashboard runs without one. Only an authenticated action can start it. */
static const volatile u32 release_id[]={0x42534f50,POS_VERSION,0x38444e45};
static u32 device[16];
static u64 base_address, next_input;
typedef u32 input_fn(u64,u32,u32 *);
static u32 extension(u32 command) {
    if (release_id[1]!=9) return 0;
    const volatile u32 *image=(const volatile u32 *)((u64)positron+0x3700);
    if (*image!=0x3153554d) return 0;
    return ((input_fn *)(image+1))(base_address,command,device);
}
static void stop_input(void) {
    if (device[0]==1 || device[0]==2) extension(0);
}
static void input_tick(u64 now,u64 clock) {
    if ((device[0]!=1 && device[0]!=2) || now-next_input<clock*3) return;
    next_input=now;
    u32 data=extension(2);
    if (!(data>>31)) return;
    cursor(0x071521);
    int x=pad[4]+(signed char)(data>>8), y=pad[5]+(signed char)(data>>16);
    pad[4]=x<4 ? 4 : x>155 ? 155 : x;
    pad[5]=y<4 ? 4 : y>87 ? 87 : y;
    static u32 buttons;
    if (!buttons && (data&7)) presses++;
    buttons=data&7;
    cursor(buttons ? GREEN : AMBER);
}

int positron(struct service *api,u32 op,u32 i,u8 *data,u32 n) {
    const u32 generation=release_id[1];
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
        if (!api->clock) return -1;
        base_address=base;
        stop_input();
        detect(api->clock);
        epoch=ticks();
        pad[4]=80;
        pad[5]=46;
        shown=received=total=presses=frames=edits=perf.page=0;
    } else if (op==TICK && shown) {
        u64 now=ticks();
        meter(now,api->clock);
        input_tick(now,api->clock);
        if (now-last>api->clock*12) {
            last=now;
            if (pad[0]) {
                u64 start=ticks();
                sample();
                u64 elapsed=ticks()-start;
                sum_time+=elapsed;
                if (elapsed>peak_time) peak_time=elapsed;
                live_counts();
            }
            connection();
        }
    } else if (op==PAUSE) { stop_input(); pad[0]=0; }
    else if (op==KEY && shown && i==9) {
        perf.page^=1;
        if (perf.page) performance(1); else repaint();
    } else if (op==KEY && !pad[0]) api->type(i);
    else if (op==ACTION) {
        if (i==12 && !n && shown && generation==9 && !device[0]) { extension(1); return 0; }
        if (i==13 && !n) { stop_input(); return 0; }
        if (i>=9) return update_screen(i,data,n);
        if (i==0 && !n) { pad[0]=0; return 0; }
        if (i!=8 || n!=30 || word(data)!=30 || word(data+20)!=0x06cb || word(data+22)!=0xcd41 ||
            word(data+10)!=64 || api->config(0x900)!=0xa3698086 || !(api->config(0x904)&2) ||
            api->config(0x910)!=0xfe022004 || api->config(0x914)) return -1;
        bar=(volatile u32 *)0xfe022000ULL;
        if (bar[0xfc/4]!=0x44570140) return -1;
        copy(hid,data,30);
        pad[8]=pad[12]=1;
        pad[9]=0x2c;
        pad[0]=4;
        cursor(0x61ddeb);
    } else if (op==REPORT) {
        if (i==14) { copy(data,(const u8 *)&generation,4); return 4; }
        if (i==16) { copy(data,(u8 *)&count,4); return 4; }
        if (i==18 && generation==9) { copy(data,(u8 *)device,16); return 16; }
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
