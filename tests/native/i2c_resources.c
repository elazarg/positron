/* The same parser as the EFI parent. Every failed lookup clears both
 * returned values, even when an earlier route was valid. */
#include <assert.h>
#include <string.h>
#include "resources.h"
#include "resources_data.h"

static struct pad_wiring board = {"\\_SB.PC00.I2C0", "\\_SB.GPI0", 400000, 0x55};
static struct pad_assignment a;

static int check(const u8 *p, unsigned n, u64 dsm) {
    a = (struct pad_assignment){99,99};
    int ok = pad_resources(&a,&board,compatible,p,n,dsm);
    if (!ok) assert(!a.address && !a.descriptor);
    return ok;
}

int main(void) {
    const unsigned n = sizeof(resources);
    assert(check(resources,n,descriptor_result));
    assert(a.address == model_address && a.descriptor == descriptor_result);
    assert(!check(resources,n,0) && !check(resources,n,0x10001));
    assert(!pad_resources(&a,&board,"PNP0C51",resources,n,descriptor_result));
    assert(!pad_resources(&a,&board,"",resources,n,descriptor_result));
    assert(!check(0,n,1) && !check(resources,4097,1));
    for (unsigned i=0;i<n;++i) assert(!check(resources,i,1));

    struct pad_wiring original=board;
    board.pin++;
    assert(!check(resources,n,1));
    board=original;
    board.i2c="\\_SB.PC02.I2C0";
    assert(!check(resources,n,1));
    board=original;
    board.gpio="\\_SB.GPI";
    assert(!check(resources,n,1));
    board=original;
    board.speed=100000;
    assert(!check(resources,n,1));
    board=original;

    u8 b[2*sizeof(resources)];
    unsigned first=3+pad_word(resources+1);
    assert(first<n-2 && resources[first]==0x8c);
    unsigned second=n-2-first;
    memcpy(b,resources+first,second);
    memcpy(b+second,resources,first);
    memcpy(b+n-2,resources+n-2,2);
    assert(check(b,n,descriptor_result));
    memcpy(b,resources,first);
    memcpy(b+first,resources,n);
    assert(!check(b,n+first,1));
    memcpy(b,resources,n-2);
    memcpy(b+n-2,resources+first,second+2);
    assert(!check(b,n+second,1));
    memcpy(b,resources,n);
    b[16]=0;
    assert(!check(b,n,1));
    b[16]=0x78;
    assert(!check(b,n,1));
    memcpy(b,resources,n);
    b[first+7]^=2; /* active high */
    assert(!check(b,n,1));
    memcpy(b,resources,n);
    b[7]=1; /* 10-bit */
    assert(!check(b,n,1));
    memcpy(b,resources,n);
    u8 sum=0;
    for (unsigned i=0;i<n-1;++i) sum+=b[i];
    b[n-1]=(u8)-sum;
    assert(check(b,n,1));
    b[n-1]=sum==255 ? 2 : 1;
    assert(!check(b,n,1));
    for (unsigned i=0;i<n;++i) {
        for (unsigned j=0;j<256;++j) {
            memcpy(b,resources,n);
            b[i]=j;
            check(b,n,descriptor_result);
        }
    }
}
