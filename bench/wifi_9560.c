/* Isolated Intel 9560 INIT sequencer. No port I/O, MMIO, allocator or radio.
 * A caller owns the immutable, hash-verified image and one coherent page.
 * Consume each output once, then return its ticket only on completion.
 * On failure quiesce the device before releasing or reusing memory. */
#ifndef POSITRON_X86_BOOT_H
#include <stdint.h>
typedef uint8_t u8;
typedef uint32_t u32;
typedef uint64_t u64;
#endif

enum { TRANSFER = 1, STATUS_OR, STATUS_SET, WAIT_ALIVE, ALIVE, RF_KILL };
enum { BAD_BOARD = -1, BAD_IMAGE = -2, BAD_PAGE = -3, TIMEOUT = -4,
       IO_ERROR = -5, BAD_EVENT = -6, BAD_FRAME = -7, FW_ERROR = -8 };
enum { WIFI_TICK, COMPLETE, FAILURE, RX };

/* Exact destinations and payload lengths of this build's SEC_INIT records.
 * Firmware cannot choose arbitrary DMA addresses or transfer lengths. */
static const struct { u32 dst, size; } section[] = {
    {0x00404000, 712},   {0x00800000, 96704}, {0, 152988},
    {0x00456000, 113980}, {0x00410000, 28928}, {0x00405000, 696},
    {0xc0080000, 65536}, {0xc0880000, 32768}, {0x80448000, 56208}
};
enum { SECTIONS = sizeof(section) / sizeof(section[0]), PAGE = 4096 };

struct reg { u32 addr, value; };
struct init {
    const u8 *image;
    u8 *page;
    u64 bus, since, last;
    u32 source[SECTIONS], index, offset;
    int state;
    u32 ticket;
    struct reg writes[6]; /* six for TRANSFER, one for STATUS_*, zero otherwise */
};

static u32 le16(const u8 *p) { return p[0] | (u32)p[1] << 8; }
static u32 le32(const u8 *p) { return le16(p) | le16(p + 2) << 16; }

static int parse(struct init *s, u32 size) {
    const u8 *fw = s->image;
    if (!fw || size != 1519568 || le32(fw) || le32(fw + 4) != 0x0a4c5749 ||
        le32(fw + 72) != 46 || le32(fw + 76) != 0x7e3e4b69)
        return 0;
    u32 count = 0, cpu = 0, alive = 0, versions = 0;
    for (u32 pos = 88; pos < size;) {
        if (size - pos < 8) return 0;
        u32 type = le32(fw + pos), n = le32(fw + pos + 4);
        pos += 8;
        if (n > size - pos) return 0;
        const u8 *p = fw + pos;
        if (type == 20) {
            if (count >= SECTIONS || n != section[count].size + 4 ||
                le32(p) != section[count].dst) return 0;
            s->source[count++] = pos + 4;
        } else if (type == 25) {
            return 0; /* additional secure INIT section outside this profile */
        } else if (type == 27) {
            if (n != 4 || le32(p) != 2) return 0;
            cpu++;
        } else if (type == 36) {
            if (n != 12 || le32(p) != 46 || le32(p + 4) != 0x7e3e4b69 || le32(p + 8)) return 0;
            versions++;
        } else if (type == 48) {
            if (n % 4) return 0;
            for (u32 i = 0; i < n; i += 4)
                if (le16(p + i) == 1) {
                    if (p[i + 3] != 3) return 0;
                    alive++;
                }
        }
        pos += (n + 3) & ~3u;
    }
    return count == SECTIONS && cpu == 1 && alive == 1 && versions == 1;
}

/* One service-channel 9 transfer. No section crosses the extended address
 * window at 0x40000..0x57fff. The caller must provide exclusive NIC access. */
static int transfer(struct init *s) {
    u32 n = section[s->index].size - s->offset;
    if (n > PAGE) n = PAGE;
    const u8 *src = s->image + s->source[s->index] + s->offset;
    for (u32 i = 0; i < PAGE; i++) s->page[i] = i < n ? src[i] : 0;
    s->writes[0] = (struct reg){0x1e20, 0}; /* pause */
    s->writes[1] = (struct reg){0x19c8, section[s->index].dst + s->offset};
    s->writes[2] = (struct reg){0x1948, (u32)s->bus};
    s->writes[3] = (struct reg){0x194c, (u32)(s->bus >> 32) << 28 | n};
    s->writes[4] = (struct reg){0x1e28, 0x101003}; /* one valid buffer */
    s->writes[5] = (struct reg){0x1e20, 0x80100000}; /* start with completion */
    s->offset += n;
    return s->state = TRANSFER;
}

int wifi_begin(struct init *s, const u32 pci[3], const u8 *fw, u32 size,
               u8 *page, u32 capacity, u64 bus, u64 ms) {
    if (!pci || pci[0] != 0xa3708086 || pci[1] != 0x02800010 || pci[2] != 0x15521a56)
        return s->state = BAD_BOARD;
    if (!page || capacity != PAGE || !bus || bus % PAGE || bus >> 36)
        return s->state = BAD_PAGE;
    s->image = fw;
    if (!parse(s, size)) return s->state = BAD_IMAGE;
    s->page = page;
    s->bus = bus;
    s->since = s->last = ms;
    s->index = s->offset = 0;
    s->ticket = 1;
    return transfer(s);
}

/* One complete RX envelope without transport padding. Ignore other commands
 * without extending the deadline. Never dereference firmware debug pointers. */
static int notification(const u8 *p, u32 n) {
    if (!p || n < 8 || n > PAGE || (le32(p) & 0x3fff) != n - 4) return BAD_FRAME;
    if (le16(p + 4) != 1) return WAIT_ALIVE;
    if (n != 8 + 68 || !(le16(p + 6) & 0x8000)) return BAD_FRAME;
    if (le16(p + 8) != 0xcafe) return FW_ERROR;
    return le16(p + 10) & 1 ? RF_KILL : ALIVE;
}

int wifi_step(struct init *s, u32 event, u32 ticket, u64 ms, const u8 *packet, u32 size) {
    if (s->state < TRANSFER || s->state > WAIT_ALIVE) return s->state;
    u32 deadline = s->state == WAIT_ALIVE ? 2000 : 5000;
    if (ms < s->last || ms - s->since >= deadline) return s->state = TIMEOUT;
    s->last = ms;
    if (event == WIFI_TICK) return s->state;
    if (event == FAILURE) return s->state = IO_ERROR;
    if (ticket != s->ticket) return s->state = BAD_EVENT;
    if (event == RX && s->state == WAIT_ALIVE)
        return s->state = notification(packet, size);
    if (event != COMPLETE || s->state == WAIT_ALIVE) return s->state = BAD_EVENT;
    s->ticket++;
    s->since = ms;
    if (s->state == TRANSFER) {
        if (s->offset < section[s->index].size) return transfer(s);
        s->writes[0] = (struct reg){0x1af0, (1u << (s->index + 1)) - 1};
        return s->state = STATUS_OR;
    }
    /* This file's two CPU separators are both SEC_RT. The INIT list has no
     * delimiter. All nine entries precede both final load-status writes. */
    if (s->state == STATUS_OR) {
        s->offset = 0;
        if (++s->index < SECTIONS) return transfer(s);
        s->writes[0] = (struct reg){0x1af0, 0xffff};
        return s->state = STATUS_SET;
    }
    if (s->writes[0].value == 0xffffffff) return s->state = WAIT_ALIVE;
    s->writes[0].value = 0xffffffff;
    return s->state = STATUS_SET;
}
