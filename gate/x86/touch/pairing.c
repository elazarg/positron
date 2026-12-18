void first_key(void);
/* Do not let sound labels or a subsequent authentication erase the map. */
#include "../ble/console.c"
#pragma code_seg(".startup")
void finish_pairing(void) {
    audio_stop();
    visible=0;
}
/* First boot has no need to paint the recovery screen. F2 is explicit. */
void first_key(void) {
    u64 secret[2]={random_word(),random_word()};
    if (secret[0]==secret[1]) stop(0x502);
    audio_prepare((u8 *)secret);
    seed_init((u8 *)secret);
}
