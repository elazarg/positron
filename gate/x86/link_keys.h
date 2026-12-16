/* Numeric keyboard on the x86-link image. */
static int typing(u8 code, int keyup) {
    static const u8 set2[] = {0x45,0x16,0x1e,0x26,0x25,0x2e,0x36,0x3d,0x3e,0x46,0x66,0x5a};
    static const u8 set1[] = {0x0b,0x02,0x03,0x04,0x05,0x06,0x07,0x08,0x09,0x0a,0x0e,0x1c};
    for (unsigned i = 0; i < sizeof(set1); ++i) {
        if (code != (translated ? set1[i] : set2[i]))
            continue;
        u32 bit = 1u << i;
        if (keyup)
            down &= ~bit;
        else if (!(down & bit)) {
            down |= bit;
            return "0123456789\b\n"[i];
        }
        break;
    }
    return -1;
}
