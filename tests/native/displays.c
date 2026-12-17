/* Exercise only discovery. No execution of firmware or privileged instructions. */
#define DISPLAY_BOOT
#include "../../gate/x86/efi.c"
#include <assert.h>
#include <stdlib.h>

_Noreturn void gate_main(const struct boot_info *unused) { (void)unused; abort(); }

static u8 bytes[128] = {0,255,255,255,255,255,255,0,0x41,0x0c,0xd2,0xc0};
static struct edid edid = {128,bytes};
static struct mode_info mode = {.width=1920,.height=1080,.stride=1920};
static struct graphics_mode modes[2] = {
    {1,0,&mode,sizeof(mode),0x80000000,8294400},
    {1,0,&mode,sizeof(mode),0x90000000,8294400}
};
static struct graphics gops[2] = {{.mode=modes},{.mode=modes+1}};

static u64 handle(void *h, const struct guid *id, void **out) {
    if (id==&graphics_id) *out=h;
    else if (h==gops+1 && id->a==0x1c0c34f6) *out=&edid;
    else return EFI_UNSUPPORTED;
    return 0;
}

static u64 list(u32 which, const struct guid *id, void *key, u64 *n, void **items) {
    assert(which==2 && id==&graphics_id && !key && *n>=2*sizeof(void *));
    items[0]=gops;
    items[1]=gops+1;
    *n=2*sizeof(void *);
    return 0;
}

int main(void) {
    struct boot_services bs = {.handle_protocol=handle,.locate_handle=list};
    for (int i=0;i<127;++i) bytes[127]-=bytes[i];
    assert(discover(&bs,gops));
    assert(boot.framebuffer==modes[0].base && second.framebuffer==modes[1].base);
    assert(!primary_philips && secondary_philips);
    bytes[120]++;
    assert(!philips(&bs,gops+1));
    bytes[120]--;
    edid.size=127;
    assert(!philips(&bs,gops+1));
    second.framebuffer=0;
    modes[1].base=modes[0].base+4096;
    assert(discover(&bs,gops) && !second.framebuffer);
    modes[1].base=0x90000000;
    modes[1].size--;
    assert(discover(&bs,gops) && !second.framebuffer);
    bs.locate_handle=0;
    assert(discover(&bs,gops) && !second.framebuffer);
}
