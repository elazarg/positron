/* CPU-only queue replay. No access to device registers or firmware. */
#ifndef POS_VERSION
#define POS_VERSION 39
#endif
#include "../../bench/wifi_init.c"
#include <assert.h>
#include <string.h>

static u64 pages[EXTRA+COUNT][512] __attribute__((aligned(4096)));
static u32 regs[0x2000/4], unit[32];
static u8 out[sizeof(result)], log_space[CAP] __attribute__((aligned(4096)));

static void reset_trial(void) {
    memset(&result,0,sizeof(result));
    memset(regs,0,sizeof(regs));
    memset(unit,0,sizeof(unit));
    memset(pages,0,sizeof(pages));
    p=pages;
    records=log_space;
    csr=regs;
    vtd=unit;
    tick=100000;
    regs[GP]=0x0804000d;
    unit[7]=0xc0000000;
    result.stage=2;
    result.consumed=3;
    pages[10][256]=3;
    ((struct owner *)pages[TABLES])->state=QUARANTINED;
}

static void packet(u32 i,u32 len,u32 header,u32 a,u32 b,u32 c) {
    u32 slot=i%8, words[]={len,header,a,b,c};
    memcpy(pages[slot<4 ? 11+slot : EXTRA+slot-4],words,sizeof(words));
    ((u32 *)pages[10])[i]=slot+1;
    pages[10][256]=i+1;
}

static void step(u32 page) {
    assert(positron(0,REPORT,page,out,sizeof(out))==sizeof(result));
    assert(!memcmp(out,&result,sizeof(out)));
}

static void descriptor(u32 n,u32 op,u32 size,u32 x,u32 y,u32 z) {
    u32 cmd[]={n<<16|0x100|op,size,x,y,z};
    u64 addr=bus(CMD)+64*n;
    u32 d[]={1u<<24,(u32)addr,(u32)(addr>>32)|((8+size)<<4)};
    assert(!memcmp(&pages[EXTRA+CMD][8*n],cmd,sizeof(cmd)));
    assert(!memcmp(&pages[EXTRA+TFD][16*n],d,sizeof(d)));
    assert(regs[0x460/4]==n+1 && !result.error && result.stage==n+2);
}

int main(void) {
    reset_trial();
    assert(storage(48*4096,34)==(u8 *)(34*4096) && !storage(48*4096,35));
    step(28); /* cannot skip ahead */
    assert(!regs[0x460/4]);
    packet(3,20,0x10188,8<<16,12,0x33000000);
    step(25);
    descriptor(1,0x88,8,12<<16,8<<16,0);
    regs[0x460/4]=99;
    step(25);
    assert(regs[0x460/4]==99);
    packet(4,40,0x20088,28<<16,3,0x10009);
    step(26);
    assert(result.valid24==3 && result.active24==1);
    descriptor(2,0x88,8,3<<16,512<<16,0);
    packet(5,4,0x800000b1,0,0,0);
    packet(6,4,0x800000b1,0,0,0);
    packet(7,4,0x30098,0,0,0);
    step(27);
    descriptor(3,0x98,4,3,0,0);
    assert(result.ignored==2 && regs[0x1c80/4]==16);
    for (u32 i=0;i<8;i++) assert(pages[8][8+i]==entry(i));
    packet(8,10,0x8000006b,0x20001,123,0);
    packet(9,4,0x4016a,0,0,0);
    packet(10,10,0x8000006b,0x20002,456,0);
    packet(11,10,0x8000006b,0x20004,3,0);
    packet(12,10,0x8000006b,0x20005,7,0);
    packet(13,4,0x80000004,0,0,0);
    regs[RESET]=0x100;
    step(28);
#if POS_VERSION == 63
    assert(result.stopped==1 && ((struct owner *)pages[TABLES])->state==STOPPED);
    regs[RESET]=0;
#else
    assert(!result.stopped);
#endif
    descriptor(4,0x6a,12,0x330018,0x1f8e51db,1);
    assert(result.complete && result.sections==0x36 && result.records==4);
    assert(result.stored==24 && word(log_space+4)==123);
    assert(result.papd==8 && result.tx_power==128 && result.largest==2);
    step(29);
    assert(result.stopped==1 && ((struct owner *)pages[TABLES])->state==STOPPED);
    reset_trial();
#if POS_VERSION == 63
    /* No operator follow-up. A failed request must stop locally too. */
    result.stage=5;
    result.chains=0x33;
    regs[RESET]=0x100;
    step(28);
    assert(result.error==8 && result.stopped==1);
    assert(((struct owner *)pages[TABLES])->state==STOPPED);
    reset_trial();
#endif
    regs[GP]&=~0x08000000;
    step(25);
    assert(result.error==1 && !regs[0x460/4]);
    step(29);
    assert(result.stopped==2 && ((struct owner *)pages[TABLES])->state==QUARANTINED);
    reset_trial();
    unit[0x34/4]=2;
    step(25);
    assert(result.error==1 && result.faults==2 && !regs[0x460/4]);
    reset_trial();
    packet(3,20,0x20088,8<<16,12,0);
    step(25);
    assert(result.error==4);
    reset_trial();
    packet(3,20,0x10088,8<<16,12,0);
    ((u32 *)pages[10])[3]=99;
    step(25);
    assert(result.error==2);
    reset_trial();
    packet(3,16,0x10088,8<<16,12,0);
    step(25);
    assert(result.error==5);
    reset_trial();
    packet(3,10,0x8000006b,0x40004,1,0);
    assert(receive(4,0x6a,0,0)==6 && !result.stored);
    reset_trial();
    /* Three frames share a receive page. The marker hides stale bytes. */
    reset_trial();
    packet(3,4,0x4016a,0,0,0);
    u32 *r=(void *)pages[14];
    r[16]=10; r[17]=0x8001006b; r[18]=0x20004; r[19]=3;
    r[32]=4; r[33]=0x80020004; r[48]=0x55550000; r[64]=4092;
    assert(!receive(4,0x6a,0,0) && result.complete && result.packed==2);
    assert(result.papd==8 && result.consumed==4 && !r[16] && !r[64]);
    reset_trial();
    packet(3,4,0x4016a,0,0,0);
    r[16]=4092; r[17]=0x8001006b;
    assert(receive(4,0x6a,0,0)==3 && !result.stored);
    reset_trial();
    /* The eighth real notification exceeded the original four pages. */
    result.stored=15480;
    packet(3,3088,0x8008006b,3080u<<16|5,1,0);
    assert(save((volatile u32 *)pages[14],3088) && result.stored==18564);
    assert(result.tx_power==2 && result.largest==3080);
    reset_trial();
    result.stored=CAP-5;
    packet(3,10,0x8000006b,0x20004,1,0);
    assert(receive(4,0x6a,0,0)==6 && result.stored==CAP-5);
    reset_trial();
    packet(3,4,0x80000004,0,0,0);
    packet(4,4,0x4006a,0,0,0);
    assert(!receive(4,0x6a,0,0) && result.complete && result.consumed==5);
    reset_trial();
    packet(3,4,0x4006a,0,0,0);
    assert(receive(4,0x6a,0,0)==8 && !result.complete);
    reset_trial();
    step(25);
    assert(result.error==8);
    regs[0x460/4]=99;
    step(25);
    assert(regs[0x460/4]==99);
    return 0;
}
