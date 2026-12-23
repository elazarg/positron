/* Exercise the lab adapter without firmware or an emulator. */
#include <assert.h>
#include <string.h>
#ifndef __clang__
#define __builtin_memcpy_inline memcpy
#endif
#include "../../bench/portable_boot/tablet.c"
#include "media.c"

const struct fingerprint mouse_pin = {0}, pack_pin = {0};

int main(void) {
    struct absolute state;
    u8 contact[] = {1, 0x99, 0x31, 0x77, 0x17, 0};
    u8 release[6] = {0};
    packet(0, 0, 0, 0);
    assert(read_tablet(0, &state) == UNSUPPORTED);
    packet(contact, 6, 0, 0);
    packet(0, 0, 0, 0);
    packet(release, 6, 0, 0);
    assert(!read_tablet(0, &state));
    assert(state.buttons == 1 && state.x == 12697 && state.y == 6007);
    assert(!read_tablet(0, &state));
    assert(!state.buttons && !state.x && !state.y);
    assert(read_tablet(0, &state) == UNSUPPORTED);

    packet(0, 0, 0, 1);
    packet(contact, 6, 0, 0);
    assert(failed && read_tablet(0, &state) == UNSUPPORTED);
    failed = 0;
    packet(contact, 3, 0, 0);
    assert(failed);
    failed = 0;
    contact[4] = 128;
    packet(contact, 6, 0, 0);
    assert(failed);
    return 0;
}
