/* Signed dashboard runtime for the verified db35776 receiver. This release
 * borrows its immutable boot_info and font. No address comes from the wire. */
#include "pad.h"
extern u32 dw_transfer(volatile u32 *,u32 *,u32,u8 *);
static const struct boot_info *screen;
static const u8 *font;
static u32 ink, count, online;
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
static int draw(u8 *p,u32 n) {
    if (!n || n>128) return -1;
    while (n) {
        if (n<9) return -1;
        u32 kind=p[0], size=kind>=128 ? 9+kind-128 : 12;
        if (size>n) return -1;
        color(p[1]<<16 | p[2]<<8 | p[3]);
        int x=(short)word(p+4), y=(short)word(p+6);
        if (kind>=128) {
            u32 k=p[8];
            if (!k || k>6) return -1;
            for (u32 i=9; i<size; i++,x+=6*k) {
                if (p[i]<32 || p[i]>126) return -1;
                for (u32 a=0; a<7; a++) for (u32 b=0; b<5; b++)
                    if (font[p[i]*7+a] & (16>>b)) rect(x+b*k,y+a*k,k,k);
            }
        } else {
            int a=(short)word(p+8), b=(short)word(p+10);
            if (__builtin_abs(x)>2048 || __builtin_abs(y)>2048 ||
                __builtin_abs(a)>2048 || __builtin_abs(b)>2048) return -1;
            if (kind==0) rect(x,y,a,b);
            else if (kind==1) line(x,y,a,b);
            else if (kind==2) circle(x,y,a);
            else return -1;
        }
        count++;
        p+=size;
        n-=size;
    }
    return 0;
}

static void cursor(u32 c) {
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
    draw(label,sizeof(label));
    count--;
    rect(820,22,6,6);
}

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
        pad[4]=80;
        pad[5]=46;
    } else if (op==TICK && pad[0] && ticks()-last>api->clock*12) {
        last=ticks();
        sample();
        connection();
    } else if (op==PAUSE) pad[0]=0;
    else if (op==KEY && !pad[0]) api->type(i);
    else if (op==ACTION) {
        if (i==7) { online=0; return draw(data,n); }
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
        if (i==3 && pad[12]) { copy(data,hid,30); return 30; }
        if (i!=2) return -1;
        copy(data,(u8 *)api->hardware,sizeof(info));
        copy(data+sizeof(info),(u8 *)pad,sizeof(pad));
        return sizeof(info)+sizeof(pad);
    }
    return 0;
}
