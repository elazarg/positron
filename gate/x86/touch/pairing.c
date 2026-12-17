/* Do not let sound labels or a subsequent authentication erase the map. */
#include "../ble/console.c"
#pragma code_seg(".startup")
void finish_pairing(void) {
    audio_stop();
    visible=0;
}
