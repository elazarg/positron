/* QR Model 2, version 2-M, mask 0. The only input is a 128-bit key.
 * Encode the same uppercase hex as the manual prompt, without a URL. */
#include "seed.h"

static void bits(u8 *data, u32 *pos, u32 value, u32 n) {
    while (n) {
        data[*pos / 8] |= ((value >> --n) & 1) << (7 - *pos % 8);
        (*pos)++;
    }
}

static u8 multiply(u32 a, u32 b) {
    u32 v = 0;
    while (b) {
        if (b & 1) v ^= a;
        a = (a << 1) ^ ((a & 128) ? 0x11d : 0);
        b >>= 1;
    }
    return v;
}

/* One 28-byte block. The polynomial has roots 2^0 through 2^15 in GF(256). */
static void codewords(const u8 *key, u8 *data) {
    static const u8 gen[16] = {59, 13, 104, 189, 68, 209, 30, 8, 163, 65, 41, 229, 98, 50, 36, 59};
    u32 pos = 0;
    bits(data, &pos, 2, 4);
    bits(data, &pos, 32, 9);
    for (u32 i = 0; i < 16; i++)
        bits(data, &pos, (key[i] >> 4) * 45 + (key[i] & 15), 11);
    /* 189 payload bits, four terminator bits and seven zero pad bits. */
    data[25] = data[27] = 0xec;
    data[26] = 0x11;
    u8 *parity = data + 28;
    for (u32 i = 0; i < 28; i++) {
        u8 top = data[i] ^ parity[0];
        for (u32 j = 0; j < 16; j++)
            parity[j] = (j == 15 ? 0 : parity[j + 1]) ^ multiply(top, gen[j]);
    }
}

/* During layout, 2 and 3 reserve the light and dark function modules. */
static void pattern(u8 m[25][25], int x, int y, int size) {
    for (int j = -size; j <= size; j++) {
        for (int i = -size; i <= size; i++) {
            if ((u32)(x + i) >= 25 || (u32)(y + j) >= 25) continue;
            int a = i < 0 ? -i : i, b = j < 0 ? -j : j;
            int r = a > b ? a : b;
            m[y + j][x + i] = 2 + (size == 4 ? r != 4 && r != 2 : r != 1);
        }
    }
}

void key_qr(const u8 *key, u8 m[25][25]) {
    u8 data[45] = {0}; /* Last byte supplies the seven remainder bits. */
    codewords(key, data);
    for (int y = 0; y < 25; y++)
        for (int x = 0; x < 25; x++) m[y][x] = 0;
    for (int i = 8; i <= 16; i++) m[6][i] = m[i][6] = 3 - (i & 1);
    pattern(m, 3, 3, 4);
    pattern(m, 21, 3, 4);
    pattern(m, 3, 21, 4);
    pattern(m, 18, 18, 2);
    for (int i = 0; i < 15; i++) {
        u8 bit = 2 + ((0x5412 >> i) & 1);
        if (i < 8) {
            m[i < 6 ? i : i + 1][8] = bit;
            m[8][24 - i] = bit;
        } else {
            m[8][i == 8 ? 7 : 14 - i] = bit;
            m[10 + i][8] = bit;
        }
    }
    m[17][8] = 3;
    u32 pos = 0;
    for (int col = 24, up = 1; col > 0; col -= 2, up ^= 1) {
        if (col == 6) col--;
        for (int row = 0; row < 25; row++) {
            int y = up ? 24 - row : row;
            for (int x = col; x >= col - 1; x--) {
                if (m[y][x]) continue;
                u32 bit = (data[pos / 8] >> (7 - pos % 8)) & 1;
                m[y][x] = bit ^ !((x + y) & 1);
                pos++;
            }
        }
    }
}
