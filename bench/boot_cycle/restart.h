/* UEFI 2.10 §§3,8. Only BootNext can be written. Never edit BootOrder,
 * create boot options or overwrite someone else's pending selection. */
#include "../../tools/boot_cycle/efi.h"
#include "../../tools/boot_cycle/path.h"
#include "acpi.h"
#if POS_VERSION == 89
#include "../dev_cycle/partition.h"
#endif
#define EFI_MISSING 0x800000000000000eULL
enum { NO_PATH=1, NO_CURRENT, NO_ENTRY, DIFFERENT_DEVICE, NEXT_BUSY, NO_ORDER, NO_RESET };
static u8 option[2048];

/* Check the actual boot path at entry, before selection, after selection
 * and just before reset. Only a matching, active USB option qualifies. */
static int current_boot(const struct ticket *t,u8 *order,u32 *first,u32 *selected) {
    struct runtime_services *rt=t->rt;
    if (!t->path_size || t->boot>=NO_BOOT || !runtime_ok(rt)) return NO_PATH;
    u16 id=0,name[]=u"Boot0000";
    u32 attrs=0;
    u64 n=2;
    if (rt->get(u"BootCurrent",&variables,0,&n,&id) || n!=2 || id!=t->boot)
        return NO_CURRENT;
    for (u32 i=0;i<4;i++) name[7-i]="0123456789ABCDEF"[(id>>(i*4))&15];
    n=sizeof(option);
    if (rt->get(name,&variables,&attrs,&n,option) || n>sizeof(option) || (attrs&7)!=7)
        return NO_ENTRY;
#if POS_VERSION == 89
    /* The paired development medium also boots via a complete HD/File
     * option. Tie every later verification to this exact firmware record,
     * including its description and optional data, and to BootOrder. */
    u8 identity[64];
    if (!boot_option(t,option,n) && !short_option(t,option,n)) return DIFFERENT_DEVICE;
    sha256(option,n,identity);
#else
    if (!boot_option(t,option,n)) return DIFFERENT_DEVICE;
#endif
    n=2;
    u64 result=rt->get(u"BootNext",&variables,&attrs,&n,&id);
    if (result!=EFI_MISSING && (result || attrs!=7 || n!=2 || id!=t->boot))
        return NEXT_BUSY;
    *selected=!result;
    n=sizeof(option);
    if (rt->get(u"BootOrder",&variables,0,&n,option) || !n || (n&1) || n>sizeof(option))
        return NO_ORDER;
    *first=word(option)==t->boot;
#if POS_VERSION == 89
    sha256(option,n,identity+32);
    sha256(identity,sizeof(identity),order);
#else
    sha256(option,n,order);
#endif
    return 0;
}

static int boot_matches(const struct ticket *t,const u8 *expected,u32 *selected) {
    u8 order[32];
    u32 first;
    return !current_boot(t,order,&first,selected) && same(order,expected,32);
}
static int select_usb(const struct ticket *t,const u8 *expected) {
    u32 selected;
    if (!boot_matches(t,expected,&selected)) return 61;
    u16 id=t->boot;
    if (!selected && t->rt->set(u"BootNext",&variables,7,2,&id)) return 62;
    if (!boot_matches(t,expected,&selected) || !selected) return 63;
    return 0;
}

enum { PREDATOR_RESET=1, GUEST_RESET=2 };
static u32 method(const struct boot_info *boot,u32 host_id) {
    struct reset_info r={0};
    fadt(boot,&r);
    if (r.tables!=1 || !r.flags || r.space!=1 || r.width!=8 || r.offset) return 0;
    if (host_id==0xa36d8086 && r.port==0xb2 && r.value==0xfb && r.access==1)
        return PREDATOR_RESET;
    if (host_id==0x000d1b36 && r.port==0xcf9 && r.value==15 && r.access==0)
        return GUEST_RESET;
    return 0;
}

/* ACPI 6.5 §4.8.3.6. Both descriptions are exact measured FADT tuples.
 * Neither the port nor the byte is an operator argument. */
static int reset_boot(const struct ticket *t,const u8 *expected,u32 kind) {
    u32 selected;
    if (!boot_matches(t,expected,&selected) || !selected) return 64;
    if (kind==PREDATOR_RESET)
        __asm__ volatile("outb %%al,$0xb2" :: "a"(0xfb) : "memory");
    else if (kind==GUEST_RESET)
        __asm__ volatile("outb %%al,%%dx" :: "a"(15),"d"(0xcf9) : "memory");
    return 65;
}
