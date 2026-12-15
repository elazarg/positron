/* ThinkPad bring-up. No device writes, DMA, credential handling or RF work. */
#include "boot.h"

/* x86 PCI configuration mechanism 1. Select only integrated 00:14.3.
 * Interrupts are off and the gate is single-CPU. Restore the selector. */
static u32 read_port(u16 port) {
    u32 value;
    __asm__ volatile("inl %1,%0" : "=a"(value) : "d"(port));
    return value;
}

static void select_config(u32 address) {
    __asm__ volatile("outl %0,%1" :: "a"(address), "d"((u16)0xcf8));
}

static u32 config(u32 offset) {
    select_config(0x80000000u | (0x14 << 11) | (3 << 8) | offset);
    return read_port(0xcfc);
}

int radio_match(u32 id, u32 class_rev, u32 subsystem) {
    return id == 0x7e408086 && class_rev == 0x02800020 && subsystem == 0x00908086;
}

int radio_probe(void) {
    u32 old = read_port(0xcf8);
    u32 id = config(0);
    int match = id == 0x7e408086 && radio_match(id, config(8), config(0x2c));
    select_config(old);
    return match;
}

static u32 word(const u8 *p) {
    return p[0] | (u32)p[1] << 8 | (u32)p[2] << 16 | (u32)p[3] << 24;
}

/* Structural check of the installed ma-b0-gf-a0 build. Intel TLVs have
 * four-byte padding. Count SEC_RT records including section separators.
 * This does not authenticate firmware, select a SKU or load the NIC. */
int radio_parse(const u8 *data, u32 size, int pnvm) {
    u32 pos = 0, sections = 0, versions = 0, skus = 0;
    if (pnvm) {
        if (size != 55096) return 0;
    } else {
        if (size != 1752652 || word(data) || word(data+4) != 0x0a4c5749 ||
            word(data+72) != 89 || word(data+76) != 0x123cf747)
            return 0;
        pos = 88;
    }
    while (pos < size) {
        if (size-pos < 8) return 0;
        u32 type = word(data+pos), len = word(data+pos+4);
        pos += 8;
        if (len > size-pos) return 0;
        const u8 *p = data+pos;
        if (type == 19) {
            if (len < 4) return 0;
            ++sections;
        } else if (type == 36 && !pnvm) {
            if (len != 12 || word(p) != 89 || word(p+4) != 0x123cf747 || word(p+8))
                return 0;
            ++versions;
        } else if (type == 64 && pnvm) {
            if (len != 12) return 0;
            ++skus;
        } else if (type == 62 && pnvm) {
            if (len != 4 || word(p) != 0x472fbe9b) return 0;
            ++versions;
        }
        pos += (len+3) & ~3u;
    }
    return pnvm ? skus == 4 && versions == 4 && sections == 8 :
                  versions == 1 && sections == 60;
}
