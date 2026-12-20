/* Test payload for disposable QEMU only. Signal entry on isa-debugcon,
 * then leave the sole emulated CPU halted, unable to confirm the trial. */
_Noreturn void efi_main(void) {
    const char *p="STALL\n";
    while (*p) {
        __asm__ volatile("outb %%al,$0xe9" :: "a"(*p));
        p++;
    }
    for (;;) __asm__ volatile("cli; hlt");
}
