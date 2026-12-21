/* Boot services are gone. A USB error can precede seed_init(), so type
 * directly into the resident pad. There is no working remote session. */
__attribute__((section(".uefi"))) static const char pad_title[]="POSITRON   /   LOCAL PAD";
__attribute__((section(".uefi"))) static const char pad_help[]="TYPE BELOW   /   MEMORY ONLY   /   CTRL ALT DEL CLEARS";
__attribute__((section(".uefi"))) static const char pad_retry[]="REBOOT AND PRESS SPACE AT THE LAPTOP PROMPT FOR PORTABLE MODE";
__attribute__((section(".startup"),noinline)) static _Noreturn void local_input(void) {
    local_only=1;
    cursor=0;
    dirty=1;
    text(&panel,0,12,2,CYAN,pad_title);
    text(&panel,0,160,1,WHITE,pad_help);
    text(&panel,0,316,1,CYAN,pad_retry);
    for (;;) {
        redraw();
        int key=key_poll();
        if (key==260) { cursor=0; dirty=1; }
        else if (key>=0 && key<256) console_byte(key);
        wait_ticks(ticks_per_ms/2);
    }
}
