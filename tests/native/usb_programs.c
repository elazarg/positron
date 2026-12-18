/* Exercise the receiver's bounded staging operation without activation. */
#include <assert.h>
#include <string.h>
#include "touch/pad.h"

enum { HEADER=312, BANK=32768, CATALOG_COUNT=21, CATALOG_SIZE=218 };
static u8 stage[HEADER+BANK], request[HEADER+4];
static struct { u32 trial, staged; } live;
static u64 last_chunk;
static u32 number(const u8 *p) { return word(p) | word(p+2)<<16; }

#include "touch/preload.h"

/* Start, size, binding position, binding width. Body is at byte 210. */
const u8 catalog[CATALOG_SIZE]={
    [140]=210,0,0,0, 8,0, 3,0, 2,0,
    [150]=210,0,0,0, 8,0, 0,0, 0,0,
    [160]=209,0,0,0, 8,0, 0,0, 0,0,
    [170]=211,0,0,0, 8,0, 0,0, 0,0,
    [180]=255,255,255,255, 8,0, 0,0, 0,0,
    [190]=210,0,0,0, 8,0, 7,0, 2,0,
    [200]=210,0,0,0, 0,0, 0,0, 0,0,
    [210]=1,2,3,4,5,6,7,8
};

static void denied(u32 version, u32 n) {
    put(request+8,version);
    u32 staged=live.staged;
    u64 last=last_chunk;
    assert(stage_program(request,n)==-1);
    assert(last_chunk==last && live.staged==staged);
}

int main(void) {
    memset(stage,0x55,sizeof(stage));
    put(request+12,8);
    denied(14,0);
    denied(14,HEADER-1);
    denied(14,HEADER+1);
    denied(14,HEADER+3);
    for (u32 i=16;i<=21;i++) denied(i,HEADER+(i==19 ? 2 : 0));
    denied(65535,HEADER);
    put(request+12,7);
    denied(14,HEADER+2);
    put(request+12,8);
    live.trial=1;
    denied(14,HEADER+2);
    live.trial=0;
    assert(!live.staged && !last_chunk);
    for (u32 i=0;i<sizeof(stage);i++) assert(stage[i]==0x55);
    request[HEADER]=42;
    request[HEADER+1]=43;
    assert(!stage_program(request,HEADER+2));
    assert(live.staged==HEADER+8 && last_chunk && !memcmp(stage,request,HEADER));
    const u8 bound[]={1,2,3,42,43,6,7,8};
    assert(!memcmp(stage+HEADER,bound,8) && stage[HEADER+8]==0x55);
    denied(15,HEADER);
    assert(!memcmp(stage+HEADER,bound,8));
    live.staged=0;
    assert(!stage_program(request,HEADER));
    assert(!memcmp(stage+HEADER,catalog+210,8));
    return 0;
}
