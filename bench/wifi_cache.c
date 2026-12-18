/* Temporary CPU-only firmware cache for the two measured receivers.
 * Signed bank layout: fixed executable, part and length, LZ4 block.
 * The survey form carries the expected digest of each part instead.
 * The firmware is data, never called or offered to any device. */
#include "touch/pad.h"
enum { CODE=1536, CHUNK=32768, SIZE=1519568, PARTS=(SIZE+CHUNK-1)/CHUNK,
       FIRST=64, END=440, SCRATCH=0x2f9000 };
_Static_assert(SIZE <= (END-FIRST)*4096, "cache exceeds unpublished pages");
static u32 size_of(u32 part) {
    return part+1==PARTS ? SIZE-part*CHUNK : CHUNK;
}

static int length(const u8 *src,u32 n,u32 *i,u32 *len) {
    if (*len==15) {
        u32 x;
        do {
            if (*i>=n) return -1;
            x=src[(*i)++];
            *len+=x;
        } while (x==255);
    }
    return 0;
}

/* One independent raw block, without a dictionary. Offsets are backward
 * distances within this part. Overlapping matches expand byte by byte. */
static int unpack(const u8 *src,u32 n,u8 *dst,u32 size) {
    u32 i=0,used=0;
    while (i<n) {
        u32 token=src[i++], literals=token>>4, match=token&15;
        if (length(src,n,&i,&literals) || literals>n-i || literals>size-used) return -1;
        copy(dst+used,src+i,literals);
        i+=literals;
        used+=literals;
        if (i==n) return used==size ? 0 : -1;
        if (n-i<2) return -1;
        u32 distance=word(src+i);
        i+=2;
        if (!distance || distance>used || length(src,n,&i,&match) ||
            match+4>size-used) return -1;
        for (u32 j=0; j<match+4; j++,used++) dst[used]=dst[used-distance];
    }
    return -1;
}

int positron(struct service *api,u32 op,u32 page,u8 *dst,u32 n) {
    if (op==ACTION) return -1;
    if (op!=START && op!=REPORT) return 0;
    u64 base=(u64)api->hardware-0x2dc9b8;
    if ((u64)api->config!=base+0xd190 || (u64)api->point!=base+0x6220) return -1;
    const struct boot_info *s=(const void *)(base+0x120f0);
    if (s->image_base!=base || s->image_size<SCRATCH+END*4096 ||
        *(volatile const u32 *)(base+0x2e7064)>FIRST) return -1;
    u8 *cache=(void *)(base+SCRATCH+FIRST*4096);
    const u8 *data=(const void *)(((u64)positron&~4095ull)+CODE);
    u32 part=word(data), size=word(data+2);
    data+=4;
    if (part>PARTS || !size || size>32768-CODE-4) return -1;
    if (op==START) {
        if (part==PARTS) return size==32*PARTS ? 0 : -1;
        return unpack(data,size,cache+part*CHUNK,size_of(part));
    }
    if (page==14 && n>=4) { put(dst,15); put(dst+2,0); return 4; }
    if (page!=24 || n<40) return -1;
    void (*hash)(const u8 *,u32,u8 *)=(void *)(base+0x81a0);
    if (part!=PARTS) {
        hash(cache+part*CHUNK,size_of(part),dst);
        return 32;
    }
    u64 present=0;
    for (u32 i=0; i<PARTS; i++) {
        hash(cache+i*CHUNK,size_of(i),dst);
        u32 diff=0;
        for (u32 j=0; j<32; j++) diff|=dst[j]^data[i*32+j];
        if (!diff) present|=1ull<<i;
    }
    hash(cache,SIZE,dst);
    for (u32 j=0; j<8; j++) dst[32+j]=present>>(8*j);
    return 40;
}
