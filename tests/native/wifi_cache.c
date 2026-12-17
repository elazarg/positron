#include "../../bench/wifi_cache.c"
#include <assert.h>
#include <string.h>

int main(void) {
    u8 block[]={0x14, 'A', 1, 0, 0x50, 1,2,3,4,5};
    u8 dst[16]={0};
    assert(!unpack(block,sizeof(block),dst+1,14));
    assert(!memcmp(dst+1,"AAAAAAAAA\1\2\3\4\5",14));
    assert(dst[0]==0 && dst[15]==0);
    for (u32 i=0; i<sizeof(block); i++) assert(unpack(block,i,dst+1,14)<0);
    assert(unpack(block,sizeof(block),dst+1,13)<0);
    assert(unpack(block,sizeof(block),dst+1,15)<0);
    block[2]=0;
    assert(unpack(block,sizeof(block),dst+1,14)<0);
    block[2]=2;
    assert(unpack(block,sizeof(block),dst+1,14)<0);
    block[2]=1;
    block[0]=0x1f;
    assert(unpack(block,sizeof(block),dst+1,14)<0);
    memset(block,255,sizeof(block));
    assert(unpack(block,sizeof(block),dst+1,14)<0);
    assert(dst[0]==0 && dst[15]==0);
    assert(size_of(PARTS-1)+(PARTS-1)*CHUNK==SIZE);
    return 0;
}
