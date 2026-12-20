/* The former receiver kept two complete drivers. At startup we need only
 * the measured generation 6 transfer() and probe() from touch/control.c.
 * Their descriptor-size checks use sizeof(reports) and sizeof(input).
 * No remote commands are accepted by this keyboard-only fallback. */
#include "pad.h"
extern u32 dw_transfer(volatile u32 *,u32 *,u32,u8 *);
static struct service *api;
static struct { u32 mode,error,bus,device,status,resets,ready; } pad;
static volatile u32 *bar;
u8 descriptor[30],input[128];
static void fail(u32 code) { pad.error=code; }
typedef u8 reports[1024];
#include "probe.h"

static u32 number(const u8 *p) { return word(p) | word(p+2)<<16; }
int prepare(struct service *s) {
    u32 i=0;
    while (i<6 && (number(info.names[i])!=0x414e5953 || number(info.names[i]+4)!=0x35424437)) i++;
    if (i==6 || info.bus[0]!=0xa3688086 || info.bus[1]!=0xa3698086) return 0;
    api=s;
    probe(1,1);
    if (!pad.ready || word(descriptor+22)!=0xcd41 || word(descriptor+10)!=64 ||
        word(descriptor+16)!=0x22 || word(descriptor+18)!=0x23) return 0;
    if (!transfer(word(descriptor+16)|0x08000000,4,input,0)) return 0;
    wait_ticks(ms(250));
    if (!transfer(word(descriptor+16)|0x01000000,4,input,0)) return 0;
    wait_ticks(ms(250));
    return 1;
}

int positron(struct service *s,u32 op,u32 i,u8 *p,u32 n) {
    if (op==KEY) s->type(i);
    if (op==REPORT && i==14 && n>=4) { put(p,1); put(p+2,0); return 4; }
    return op==REPORT || op==ACTION ? -1 : 0;
}
