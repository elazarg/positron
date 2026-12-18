#pragma once
/* The cache ends before page 435. Paging uses 435 and 436. The
 * dashboard starts at 440. Nothing maps page 437 for radio DMA. */
enum { PAIR_SLOT=437-48 };
struct group_key {
    u64 since, clock;
    u8 name[24], pmk[32];
};
static void erase(void *data,u32 size) {
    volatile u8 *p=data;
    while (size--) *p++=0;
}
static int key_equal(const u8 *a,const u8 *b,u32 n) {
    u32 diff=0;
    for (u32 i=0;i<n;i++) diff|=a[i]^b[i];
    return diff==0;
}
static int random32(u8 *out) {
    u32 a,b,c,d;
    __asm__ volatile("cpuid":"=a"(a),"=b"(b),"=c"(c),"=d"(d):"a"(1),"c"(0));
    if (!(c&(1u<<30))) return 0;
    u64 last=0;
    for (u32 n=0;n<4;n++) {
        u8 ok=0;
        u64 x;
        for (u32 i=0;i<10 && !ok;i++)
            __asm__ volatile("rdrand %0; setc %1":"=&r"(x),"=qm"(ok)::"cc");
        if (!ok || !x || x==~0ull || x==last) return 0;
        copy(out+8*n,(const u8 *)&x,8);
        last=x;
    }
    return 1;
}
