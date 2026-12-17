#include "../../bench/wifi_board.c"
#include <assert.h>
#include <string.h>

int main(void) {
    u8 table[128]={0};
    u8 *all=table+48, *specific=all+16, *endpoint=specific+16;
    u8 *reserved=specific+24;
    all[2]=16;
    all[4]=1;
    specific[2]=24;
    endpoint[0]=1;
    endpoint[1]=8;
    endpoint[6]=20;
    endpoint[7]=3;
    reserved[0]=1;
    reserved[2]=32;
    memcpy(reserved+24,endpoint,8);
    reserved[31]=0;
    struct findings f={0};
    assert(!dmar(&f,table,120));
    assert(f.wifi==2 && f.usb==1 && f.units==2);
    assert(!f.translation && !f.wifi_reserved && f.usb_reserved==1);
    for (int n=89; n<120; n++) {
        f=(struct findings){0};
        assert(dmar(&f,table,n)<0);
    }
    specific[4]=1;
    f=(struct findings){0};
    assert(dmar(&f,table,120)<0);
    specific[4]=0;
    for (int n=0; n<=255; n++) {
        endpoint[1]=n;
        f=(struct findings){0};
        assert((dmar(&f,table,120)==0)==(n==8));
    }
    endpoint[1]=8;
    endpoint[5]=1;
    f=(struct findings){0};
    assert(!dmar(&f,table,120) && f.wifi==1);
    u64 d[5]={7,0x80003000,0,1,0};
    struct boot_info s={.descriptors=1,.map_step=40};
    u64 base=(u64)d-0x12130;
    assert(!aperture(&s,base,0x80000004));
    assert(aperture(&s,base,0x80004004));
    assert(!aperture(&s,base,0x80001004));
    assert(!aperture(&s,base,0xfec00004));
    d[0]=11;
    assert(aperture(&s,base,0x80000004));
    return 0;
}
