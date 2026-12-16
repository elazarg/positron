/* Select a signed local firmware pair by Intel Read Version. The older
 * controller has a fixed response, the AX211 returns a list of fields. */
#include "seed.h"
extern const u8 *hci(u32 op, const u8 *, u32 n, u32 minimum);
extern void intel_wait(u32 boot);
u8 sfi[3][832 * 1024], ddc[3][1024];
u32 sfi_size[3], ddc_size[3];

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

static int ax_version(u32 *ecdsa) {
    const u8 all = 0xff;
    const u8 *v = hci(0xfc05, &all, 1, 4);
    u32 top[2] = {0}, image = 0, limited = 255, engine = 255;
    for (u32 i = 1; i < hci_length;) {
        if (i + 2 > hci_length || i + 2 + v[i + 1] > hci_length) stop(0x404);
        const u8 *value = v + i + 2;
        u32 type = v[i], len = v[i + 1];
        if ((type == 0x10 || type == 0x11) && len == 4)
            top[type - 0x10] = ((word(value) & 4095) << 4) | (value[3] & 15);
        if (type == 0x1c && len == 1) image = *value;
        if (type == 0x2e && len == 1) limited = *value;
        if (type == 0x2f && len == 1) engine = *value;
        i += 2 + len;
    }
    phase("INTEL AX211", top[0] << 16 | top[1]);
    /* The firmware filename uses the byte-swapped type and stepping. */
    if (top[0] != 0x8001 || top[1] != 0x4100) stop(0x405);
    if (image == 3) return 1;
    if (image != 1 || limited || engine > 1) stop(0x406);
    *ecdsa = engine;
    return 0;
}

static u32 legacy_version(void) {
    const u8 *v = hci(0xfc05, 0, 0, 10);
    phase("INTEL VERSION", word(v + 2) | word(v + 4) << 16);
    if (v[1] != 0x37 || v[2] != 17) stop(0x401);
    if (v[4] == 0x23) return 3;
    if (v[4] != 6 || v[5] != 1 || (v[3] != 0 && v[3] != 16)) stop(0x402);
    u32 index = v[3] / 16;
    const u8 *params = hci(0xfc0d, 0, 0, 23);
    if (params[21] || params[6] != 1) stop(0x403);
    return index;
}

static void check_hash(const u8 *data, u32 n, u32 file) {
    static const u8 expected[][33] = {
        "\x43\xf0\x33\xa4\x5d\x3e\x59\x4c\xa1\x35\xeb\xa9\x57\x74\xd7\xe1\x5a\xb7\xf5\xf8\x68\xee"
        "\xcc\x20\xe1\x47\x24\xcb\x92\x00\xa4\xcd", /* BT0.SFI */
        "\xa2\x51\xda\xc7\x38\x25\x30\x03\x2a\x8e\x74\x46\x0e\xdc\x5e\x22\x21\x24\x37\xf7\x0c\x5f"
        "\x57\xbe\x10\x1f\xb1\x9e\x63\x7a\xa5\xa8", /* BT0.DDC */
        "\xa0\x60\x4a\x06\x85\xa3\x22\xe0\xab\x2c\x3b\xd0\x19\xbf\x86\x24\x98\xc7\xb2\xb4\x40\xca"
        "\x6f\x51\x5e\x0c\x8d\x7f\x84\x9a\xc5\x17", /* BT16.SFI */
        "\xfe\x27\x29\x82\x57\x7e\xfd\xc2\x89\xcf\xe3\xe8\xbe\xda\xfc\xa6\x07\xc0\xb7\xd6\xc9\xdf"
        "\x1a\xab\x18\x80\xe2\x2e\xf9\x30\xd0\x77", /* BT16.DDC */
        "\x20\x5f\x22\xd7\x64\x08\x28\x3b\xad\x6d\x26\xe1\xfe\x21\xcc\x30\xcd\xb0\xc3\x31\xb4\x1d"
        "\xe1\xe6\xd0\x93\xc9\xea\x24\x01\xfe\xaa", /* BTAX.SFI */
        "\xfe\x27\x29\x82\x57\x7e\xfd\xc2\x89\xcf\xe3\xe8\xbe\xda\xfc\xa6\x07\xc0\xb7\xd6\xc9\xdf"
        "\x1a\xab\x18\x80\xe2\x2e\xf9\x30\xd0\x77", /* BTAX.DDC */
    };
    u8 digest[32];
    sha256(data, n, digest);
    for (u32 i = 0; i < 32; i++)
        if (digest[i] != expected[file][i]) stop(0x412 + (file & 1));
}

void intel_start(void) {
    u32 index = 2, ecdsa = 0;
    if (usb_product == 0x0033) {
        if (ax_version(&ecdsa)) return;
    } else {
        index = legacy_version();
        if (index == 3) return;
    }
    const u8 *f = sfi[index], *d = ddc[index];
    u32 n = sfi_size[index], m = ddc_size[index];
    u32 start = index == 2 ? 964 : 644, found = 0;
    if (n <= start || n % 4 || !m) stop(0x420 + index);
    check_hash(f, n, 2 * index);
    check_hash(d, m, 2 * index + 1);
    health.firmware = index + 1; /* zero means already operational */
    phase("LOADING RADIO", n);
    const u8 *header = f + (ecdsa ? 644 : 0);
    send_part(0, header, 128);
    send_part(3, header + 128, ecdsa ? 96 : 256);
    send_part(2, header + (ecdsa ? 224 : 388), ecdsa ? 96 : 256);
    u8 reset[8] = {0, 1, 0, 1};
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
    if (index == 2 ? !ax_version(&ecdsa) : legacy_version() != 3) stop(0x416);
    for (u32 i = 0; i < m;) {
        u32 len = 1u + d[i];
        if (len < 3 || i + len > m) stop(0x417);
        hci(0xfc8b, d + i, len, 1);
        i += len;
    }
}
