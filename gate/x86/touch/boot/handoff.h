/* Optional boot-manager handoff. The fixed receiver only records a pointer
 * supplied through EFI_LOADED_IMAGE_PROTOCOL. A signed maintenance program
 * interprets it. No firmware calls or disk format in the runtime. */
__attribute__((section(".handoff"))) void *boot_ticket;
__attribute__((section(".startup")))
u64 efi_main(void *image, struct system_table *system) {
    void *p = 0;
    if (system && system->services && system->services->handle_protocol &&
        !system->services->handle_protocol(image, &loaded_image_id, &p) && p) {
        struct loaded_image *app = p;
        if (app->options_size == 128 && app->options &&
            *(const u64 *)app->options == 0x31544b5449534f50ULL) /* POSITKT1 */
            boot_ticket = app->options;
    }
    return desktop_main(image,system);
}
