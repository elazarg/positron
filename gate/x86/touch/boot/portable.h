/* The portable application stays resident for local use. Only a positive
 * match returns success. Firmware loads the embedded image before any
 * attempt to take over USB, read pairing files or leave boot services. */
#define efi_main laptop_main
#include "handoff.h"
#undef efi_main
extern u8 portable_image[], portable_end[];
OFFSET(boot_services,load,200);
OFFSET(boot_services,start,208);
__attribute__((section(".startup")))
u64 efi_main(void *image,struct system_table *system) {
    if (!image || !system || system->header.size<sizeof(*system)) return EFI_INVALID_PARAMETER;
    struct boot_services *bs=system->services;
    if (!bs || bs->header.size<sizeof(*bs) || !bs->load || !bs->start) return EFI_INVALID_PARAMETER;
    void *child=0;
    u64 status=bs->load(0,image,0,portable_image,(u64)portable_end-(u64)portable_image,&child);
    if (status || !child || bs->start(child,0,0)) return EFI_UNSUPPORTED;
    return laptop_main(image,system);
}
