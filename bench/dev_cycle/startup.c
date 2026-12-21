/* First stage for the development stick only. The paired package still
 * owns hardware recognition, the signed selector and USB recovery. */
#include "driver.h"

u64 efi_main(void *, struct system *);
static struct machine machine;
static struct inventory inventory;
static struct request check = {.operation = PROBE, .machine = &machine};

u64 development(void *image, struct system *s) {
    if (!image || !s || s->header.signature != 0x5453595320494249ULL ||
        s->header.size < sizeof(*s) || !s->bs || s->bs->header.signature != 0x56524553544f4f42ULL ||
        s->bs->header.size < sizeof(*s->bs))
        return UNSUPPORTED;
    struct services *bs = s->bs;
    discover(s, &machine, &inventory);
    if (machine.keyboard && bs->stall && s->out && s->out->show &&
        run_driver(bs, image, &check) == PRESENT) {
        const char name[] = "Predator";
        for (unsigned i = 0; i < sizeof(name); ++i)
            if (check.hardware[i] != name[i]) return efi_main(image, s);
        s->out->show(s->out, u"POSITRON   Development USB   /   P for portable map\r\n");
        for (int i = 0; i < 40; ++i) {
            struct key key;
            if (!s->in->read(s->in, &key) && (key.code == 'p' || key.code == 'P'))
                return efi_main(image, s);
            bs->stall(50000);
        }
        check.operation = SWITCH;
        run_driver(bs, image, &check);
    }
    return efi_main(image, s);
}
