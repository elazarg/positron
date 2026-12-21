/* Firmware eligibility and the one-boot contract on ordinary byte arrays.
 * No firmware, port access, disks or keys. */
#include <assert.h>
#include <stdlib.h>
#include <string.h>
#include "restart.h"

_Noreturn void stop(u32 code) { (void)code; abort(); }

static u8 path[52], entry[128];
static u16 id=0x10af, order[]={7,0x10af}, next;
static unsigned writes, reject, no_effect, reorder, unavailable, optional;

static int named(const u16 *a,const u16 *b) {
    while (*a && *a==*b) { a++; b++; }
    return *a==*b;
}

static u64 get(const u16 *name,const struct guid *guid,u32 *attr,u64 *n,void *value) {
    assert(guid==&variables);
    const void *bytes=&id;
    u64 size=2;
    if (named(name,u"BootNext")) {
        if (!next) return EFI_MISSING;
        *attr=7;
        bytes=&next;
    } else if (named(name,u"BootOrder")) {
        if (unavailable) return EFI_MISSING;
        size=sizeof(order);
        bytes=order;
    } else if (named(name,u"Boot10AF")) {
        *attr=7;
        size=8+word(entry+4)+optional;
        bytes=entry;
    } else assert(named(name,u"BootCurrent"));
    assert(*n>=size);
    *n=size;
    memcpy(value,bytes,size);
    return 0;
}

static u64 set(const u16 *name,const struct guid *guid,u32 attr,u64 size,const void *value) {
    assert(guid==&variables && named(name,u"BootNext"));
    assert(attr==7 && size==2 && word(value)==id && !next);
    writes++;
    if (reject) return 1;
    if (!no_effect) next=id;
    if (reorder) order[0]++;
    return 0;
}

static void unused_reset(u32 a,u64 b,u64 c,const void *d) {
    (void)a; (void)b; (void)c; (void)d;
    abort();
}

static void selection(void) {
    struct runtime_services rt={
        .head={.signature=0x56524553544e5552ULL,.size=sizeof(rt)},
        .get=get, .set=set, .reset=unused_reset
    };
    struct ticket t={.rt=&rt,.boot=id};
    store32(path,0x00060503); path[4]=16; /* USB port 17 */
    store32(path+6,0x002a0104);           /* MBR partition 1 */
    store32(path+10,1); store32(path+14,2048);
    store32(path+22,120124608); store32(path+30,0x13572468);
    path[46]=path[47]=1;
    store32(path+48,0x0004ff7f);
    for (u32 i=0;i<sizeof(path);i++) assert(!boot_partition(&t,path,i));
    path[0]=3; path[1]=15; /* a generic USB class path */
    assert(!boot_partition(&t,path,sizeof(path)));
    path[1]=5;
    assert(boot_partition(&t,path,sizeof(path)) && t.port==17);
    store32(entry,1);
    put(entry+4,sizeof(path));
    copy(entry+8,path,sizeof(path));
    for (u32 i=0;i<8+sizeof(path);i++) assert(!boot_option(&t,entry,i));
    assert(boot_option(&t,entry,sizeof(entry)));
    entry[0]=0; assert(!boot_option(&t,entry,sizeof(entry))); entry[0]=1;
    entry[12]++; assert(!boot_option(&t,entry,sizeof(entry))); entry[12]--;
    entry[38]++; assert(!boot_option(&t,entry,sizeof(entry))); entry[38]--;
    /* Accept a path to the default loader only. */
    static const u16 loader[]=u"\\efi\\boot\\bootx64.efi";
    put(entry+4,56+sizeof(loader));
    put(entry+56,0x0404); put(entry+58,4+sizeof(loader));
    memcpy(entry+60,loader,sizeof(loader));
    store32(entry+60+sizeof(loader),0x0004ff7f);
    assert(boot_option(&t,entry,sizeof(entry)));
    entry[62]='x'; assert(!boot_option(&t,entry,sizeof(entry)));
    put(entry+4,10); store32(entry+14,0x0004ff7f); /* exact USB node */
    assert(boot_option(&t,entry,sizeof(entry)));

    u8 before[32];
    u32 first,selected;
    assert(!current_boot(&t,before,&first,&selected) && !first && !selected);
    order[0]++;
    assert(select_usb(&t,before)==61);
    order[0]--;
    next=7;
    assert(current_boot(&t,before,&first,&selected)==NEXT_BUSY);
    assert(select_usb(&t,before)==61 && !writes && next==7);
    next=0;
    unavailable=1;
    assert(current_boot(&t,before,&first,&selected)==NO_ORDER);
    unavailable=0;
    t.boot++;
    assert(current_boot(&t,before,&first,&selected)==NO_CURRENT);
    t.boot--;
    entry[12]++;
    assert(current_boot(&t,before,&first,&selected)==DIFFERENT_DEVICE);
    entry[12]--;
    assert(!writes);
    reject=1; assert(select_usb(&t,before)==62); reject=0;
    no_effect=1; assert(select_usb(&t,before)==63); no_effect=0;
    reorder=1; assert(select_usb(&t,before)==63); reorder=0;
    order[0]--; next=0;
    assert(!select_usb(&t,before) && next==id && order[0]==7);
    assert(!select_usb(&t,before) && writes==4); /* already selected */
    /* Method zero can never touch a port. */
    assert(reset_boot(&t,before,0)==65);
    next=0;
    assert(reset_boot(&t,before,0)==64);
#if POS_VERSION == 89
    /* A boot selected by its complete partition and removable path.
     * Optional data is outside the path but its bytes must stay fixed. */
    put(entry+4,94);
    copy(entry+8,path+6,42);
    put(entry+50,0x0404); put(entry+52,4+sizeof(loader));
    memcpy(entry+54,loader,sizeof(loader));
    store32(entry+98,0x0004ff7f);
    optional=6;
    assert(!current_boot(&t,before,&first,&selected) && !selected);
    entry[102]^=1;
    assert(select_usb(&t,before)==61 && !next && writes==4);
    entry[102]^=1;
    entry[32]^=1;
    assert(current_boot(&t,before,&first,&selected)==DIFFERENT_DEVICE);
    entry[32]^=1;
    assert(!select_usb(&t,before) && next==id && writes==5);
    entry[103]^=2;
    assert(reset_boot(&t,before,0)==64);
    entry[103]^=2;
    assert(reset_boot(&t,before,0)==65);
#endif
}

static void reset_description(void) {
    static _Alignas(4096) u8 page[4096];
    u64 map[]={9,(u64)page,0,1,0};
    struct boot_info info={.map_step=40,.descriptors=1,.image_base=(u64)map-0x12130};
    u8 *p=page+43;
    memcpy(p,"FACP",4);
    store32(p+4,129); p[8]=2;
    store32(p+112,1<<10);
    p[116]=1; p[117]=8; p[119]=1; p[120]=0xb2; p[128]=0xfb;
    for (int i=0;i<129;i++) if (i!=9) p[9]-=p[i];
    const u32 host=0xa36d8086;
    assert(method(&info,host)==PREDATOR_RESET);
    assert(!method(&info,0x000d1b36));
    p[9]++; assert(!method(&info,host)); p[9]--;
    p[120]++; p[9]--; assert(!method(&info,host)); p[120]--; p[9]++;
    memcpy(page+512,p,129);
    assert(!method(&info,host)); /* duplicate FADT */
    map[0]=7;
    assert(!method(&info,host));
}

int main(void) {
    selection();
    reset_description();
    return 0;
}
