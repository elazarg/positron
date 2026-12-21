/* Fixed QR Model 2, version 5-L, byte mode, mask 0. The placement
 * routine follows gate/x86/ble/qr.c. No pairing data or radio code. */
#include "monitor.h"

static u8 multiply(u32 a, u32 b) {
    u32 v = 0;
    while (b) {
        if (b & 1) v ^= a;
        a = (a << 1) ^ ((a & 128) ? 0x11d : 0);
        b >>= 1;
    }
    return v;
}

static void codewords(const u8 *frame, u8 *data) {
    /* 4 mode bits, 8 count bits, 106 bytes, 4 terminal zeros. */
    data[0] = 0x46;
    data[1] = 0xa0;
    for (int i = 0; i < 106; ++i) {
        data[i + 1] |= frame[i] >> 4;
        data[i + 2] = frame[i] << 4;
    }
    u8 gen[26] = {0}, *parity = data + 108;
    gen[25] = 1;
    for (int i = 0, root = 1; i < 26; ++i, root = multiply(root, 2))
        for (int j = 0; j < 26; ++j) gen[j] = multiply(gen[j], root) ^ (j == 25 ? 0 : gen[j + 1]);
    for (int i = 0; i < 108; i++) {
        u8 top = data[i] ^ parity[0];
        for (int j = 0; j < 26; j++)
            parity[j] = (j == 25 ? 0 : parity[j + 1]) ^ multiply(top, gen[j]);
    }
}

static void pattern(u8 m[37][37], int x, int y, int size) {
    for (int j = -size; j <= size; j++) {
        for (int i = -size; i <= size; i++) {
            if ((u32)(x + i) >= 37 || (u32)(y + j) >= 37) continue;
            int a = i < 0 ? -i : i, b = j < 0 ? -j : j;
            int r = a > b ? a : b;
            m[y + j][x + i] = 2 + (size == 4 ? r != 4 && r != 2 : r != 1);
        }
    }
}

void optical(const u8 *frame, u8 m[37][37]) {
    u8 data[135] = {0};
    codewords(frame, data);
    for (int y = 0; y < 37; y++)
        for (int x = 0; x < 37; x++) m[y][x] = 0;
    for (int i = 8; i <= 28; i++) m[6][i] = m[i][6] = 3 - (i & 1);
    pattern(m, 3, 3, 4);
    pattern(m, 33, 3, 4);
    pattern(m, 3, 33, 4);
    pattern(m, 30, 30, 2);
    for (int i = 0; i < 15; i++) {
        u8 bit = 2 + ((0x77c4 >> i) & 1);
        if (i < 8) {
            m[i < 6 ? i : i + 1][8] = bit;
            m[8][36 - i] = bit;
        } else {
            m[8][i == 8 ? 7 : 14 - i] = bit;
            m[22 + i][8] = bit;
        }
    }
    m[29][8] = 3;
    u32 pos = 0;
    for (int col = 36, up = 1; col > 0; col -= 2, up ^= 1) {
        if (col == 6) col--;
        for (int row = 0; row < 37; row++) {
            int y = up ? 36 - row : row;
            for (int x = col; x >= col - 1; x--) {
                if (m[y][x]) continue;
                u32 bit = (data[pos / 8] >> (7 - pos % 8)) & 1;
                m[y][x] = bit ^ !((x + y) & 1);
                pos++;
            }
        }
    }
}
