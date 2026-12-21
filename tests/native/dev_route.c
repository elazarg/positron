/* A reversible connector can use different controller port numbers. The
 * diagnostic must keep that distinction separate from an exact match. */
#include <assert.h>
#include <string.h>
#include <stdlib.h>
#include "../../bench/dev_cycle/route.c"

_Noreturn void stop(u32 code) {
    (void)code;
    abort();
}

int main(void) {
    u8 loaded[58] = {0}, boot[66] = {0};
    struct ticket t = {0};
    store32(loaded, 0x00060101);
    loaded[5] = 20;
    u8 *p = loaded + 6;
    store32(p, 0x00060503);
    p[4] = 17;
    store32(p + 6, 0x002a0104);
    store32(p + 10, 1);
    store32(p + 14, 2048);
    store32(p + 22, 64000);
    store32(p + 30, 0x12345678);
    p[46] = p[47] = 1;
    store32(p + 48, 0x0004ff7f);
    assert(boot_partition(&t, loaded, sizeof(loaded)) && t.port == 18);
    store32(boot, 1);
    put(boot + 4, sizeof(loaded));
    copy(boot + 8, loaded, sizeof(loaded));
    struct result r;
    for (u32 i = 0; i < sizeof(boot); ++i) assert(!compare(&t, boot, i, &r));
    assert(compare(&t, boot, sizeof(boot), &r));
    assert(r.active && r.exact && r.parent_matches && !r.only_port_differs);
    assert(r.option_port == 18 && r.loaded_port == 18 && r.after_usb == 0x0104);
    boot[18] = 16;
    assert(compare(&t, boot, sizeof(boot), &r));
    assert(!r.exact && r.parent_matches && r.only_port_differs && r.option_port == 17);
    assert(!boot_option(&t, boot, sizeof(boot)) && loaded[10] == 17 && t.port == 18);
    boot[44]++;
    memset(&r, 0, sizeof(r));
    assert(compare(&t, boot, sizeof(boot), &r) && !r.only_port_differs);
    boot[44]--;
    boot[13]++;
    memset(&r, 0, sizeof(r));
    assert(compare(&t, boot, sizeof(boot), &r) && !r.parent_matches && !r.only_port_differs);
    boot[13]--;
    put(boot + 4, 16);
    store32(boot + 20, 0x0004ff7f);
    assert(compare(&t, boot, sizeof(boot), &r) && !r.exact && r.only_port_differs &&
           r.after_usb == 0xff7f);
    boot[18]++;
    memset(&r, 0, sizeof(r));
    assert(compare(&t, boot, sizeof(boot), &r) && r.exact && !r.only_port_differs);
    boot[16] = 0;
    assert(!compare(&t, boot, sizeof(boot), &r));
    u8 brief[104] = {0};
    static const u16 efi[] = u"\\efi\\boot\\bootx64.efi";
    store32(brief, 1);
    put(brief + 4, 94);
    copy(brief + 8, p + 6, 42);
    put(brief + 50, 0x0404);
    put(brief + 52, 4 + sizeof(efi));
    memcpy(brief + 54, efi, sizeof(efi));
    store32(brief + 98, 0x0004ff7f);
    assert(short_option(&t, brief, 102) && !boot_option(&t, brief, 102));
    memset(&r, 0, sizeof(r));
    assert(compare(&t, brief, 102, &r) && r.same_partition && r.default_loader && r.short_match &&
           !r.exact);
    for (unsigned i = 0; i < 102; i++) assert(!short_option(&t, brief, i));
    assert(short_option(&t, brief, 104)); /* opaque OptionalData */
    put(brief + 4, 96);
    assert(!short_option(&t, brief, 104));
    put(brief + 4, 94);
    for (unsigned i = 8; i < 102; i++) {
        brief[i] ^= 1;
        assert(!short_option(&t, brief, 102));
        brief[i] ^= 1;
    }
    brief[0] = 0;
    assert(!short_option(&t, brief, 102));
    return 0;
}
