/* Only Jefferson Peak (17) boot ROM revision 1. The operator supplies
 * the local signed image matching the revision returned by Intel Read Version. */
#include "seed.h"
extern const u8 *hci(u32 op, const u8 *, u32 n, u32 minimum);
extern void intel_wait(u32 boot);
u8 sfi[2][768 * 1024], ddc[2][1024];
u32 sfi_size[2], ddc_size[2];

static void send_part(u8 type, const u8 *p, u32 n) {
    u8 block[253];
    block[0] = type;
    while (n) {
        u32 m = n > 252 ? 252 : n;
        copy(block + 1, p, m);
        hci(0xfc09, block, m + 1, 1);
        n -= m;
        p += m;
    }
}

void intel_start(void) {
    const u8 *v = hci(0xfc05, 0, 0, 10);
    phase("INTEL VERSION", word(v + 2) | word(v + 4) << 16);
    if (v[1] != 0x37 || v[2] != 17) stop(0x401);
    if (v[4] == 0x23) return;
    if (v[4] != 6 || v[5] != 1 || (v[3] != 0 && v[3] != 16)) stop(0x402);
    u32 index = v[3] / 16;
    const u8 *params = hci(0xfc0d, 0, 0, 23);
    if (params[21] || params[6] != 1) stop(0x403);
    const u8 *f = sfi[index], *d = ddc[index];
    u32 n = sfi_size[index], m = ddc_size[index];
    if (n <= 644 || n % 4 || !m) stop(0x410 + index);
    u8 digest[32];
    sha256(f, n, digest);
    const u8 *expected =
        index ? (const u8 *)"\xa0\x60\x4a\x06\x85\xa3\x22\xe0\xab\x2c\x3b\xd0\x19\xbf\x86\x24\x98"
                            "\xc7\xb2\xb4\x40\xca\x6f\x51\x5e\x0c\x8d\x7f\x84\x9a\xc5\x17"
              : (const u8 *)"\x43\xf0\x33\xa4\x5d\x3e\x59\x4c\xa1\x35\xeb\xa9\x57\x74\xd7\xe1\x5a"
                            "\xb7\xf5\xf8\x68\xee\xcc\x20\xe1\x47\x24\xcb\x92\x00\xa4\xcd";
    for (u32 i = 0; i < 32; i++)
        if (digest[i] != expected[i]) stop(0x412);
    sha256(d, m, digest);
    expected = index
                   ? (const u8 *)"\xfe\x27\x29\x82\x57\x7e\xfd\xc2\x89\xcf\xe3\xe8\xbe\xda\xfc\xa6"
                                 "\x07\xc0\xb7\xd6\xc9\xdf\x1a\xab\x18\x80\xe2\x2e\xf9\x30\xd0\x77"
                   : (const u8 *)"\xa2\x51\xda\xc7\x38\x25\x30\x03\x2a\x8e\x74\x46\x0e\xdc\x5e\x22"
                                 "\x21\x24\x37\xf7\x0c\x5f\x57\xbe\x10\x1f\xb1\x9e\x63\x7a\xa5\xa8";
    for (u32 i = 0; i < 32; i++)
        if (digest[i] != expected[i]) stop(0x413);
    phase("LOADING RADIO", n);
    send_part(0, f, 128);
    send_part(3, f + 128, 256);
    send_part(2, f + 388, 256);
    u8 reset[8] = {0, 1, 0, 1};
    u32 start = 644, found = 0;
    for (u32 i = start; i < n;) {
        if (i + 3 > n || i + 3 + f[i + 2] > n) stop(0x414);
        if (word(f + i) == 0xfc0e && f[i + 2] >= 4) {
            copy(reset + 4, f + i + 3, 4);
            found++;
        }
        i += 3 + f[i + 2];
        if (!(i % 4)) {
            send_part(1, f + start, i - start);
            start = i;
        }
    }
    if (found != 1) stop(0x415);
    intel_wait(0);
    hci(0xfc01, reset, 8, 0);
    intel_wait(1);
    if (hci(0xfc05, 0, 0, 10)[4] != 0x23) stop(0x416);
    for (u32 i = 0; i < m;) {
        u32 len = 1u + d[i];
        if (len < 3 || i + len > m) stop(0x417);
        hci(0xfc8b, d + i, len, 1);
        i += len;
    }
}
