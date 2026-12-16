/* The top 16 logical rows always belong to the keyboard and link. */
u32 dimensions(void) { return (height << 16) | surface.width; }

void span(u32 xy, u32 color, u32 length) {
    u32 x = xy & 65535, y = xy >> 16;
    if (x < surface.width && y < height && length && length <= 64)
        box(&surface, x, y + 16, lesser(length, surface.width - x), 1, color & 0xffffff);
}

static void show_qr(const u8 *secret) {
    u8 qr[25][25];
    key_qr((const u8 *)secret, qr);
    /* Four light modules of quiet zone on all sides. Clear with the digits. */
    box(&panel, 430, 94, 66, 66, 0xffffff);
    for (u32 y = 0; y < 25; y++)
        for (u32 x = 0; x < 25; x++)
            if (qr[y][x] & 1) box(&panel, 438 + x * 2, 102 + y * 2, 2, 2, 0);
}
