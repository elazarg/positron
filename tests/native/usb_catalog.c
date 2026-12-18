/* Receive one synthetic stage on stdin and return the exact staging buffer.
 * The fixture contains no owner signatures. No trial code is called. */
#include <stdio.h>
#include "touch/pad.h"
#include "catalog.inc"

enum { HEADER=312, BANK=32768 };
static u8 stage[HEADER+BANK];
static struct { u32 trial, staged; } live;
static u64 last_chunk;
static u32 number(const u8 *p) { return word(p) | word(p+2)<<16; }
#include "touch/preload.h"

int main(void) {
    u8 request[512];
    u32 n=fread(request,1,sizeof(request),stdin);
    if (ferror(stdin) || !feof(stdin) || stage_program(request,n)) return 1;
    return fwrite(stage,1,live.staged,stdout)!=live.staged;
}
