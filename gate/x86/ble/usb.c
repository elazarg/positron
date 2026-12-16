/* Single full-speed device directly on a known Intel root hub.
 * xHCI 1.1 sections 4-6. One outstanding TD per pipe, polled events.
 * All DMA buffers live in the loaded image. No hub or storage commands. */
#include "seed.h"

u32 usb_product;
struct usb_caps usb_caps;
#define LIMIT ms(2500)
#define REG(p, off) (*(volatile u32 *)((u64)(p) + (off)))
#define WIDE(p, off) (*(volatile u64 *)((u64)(p) + (off)))
struct trb {
    u64 address;
    u32 length, flags;
};
static _Alignas(4096) volatile struct trb rings[7][256];
/* HCSPARAMS2 specifies a ten-bit count. Reserve zero-filled pages in
 * the loaded image and publish only the controller's requested subset. */
enum { MAX_SCRATCH = 1023 };
static _Alignas(4096) u8 in[4096], out[4096], scratch[MAX_SCRATCH][4096];
static _Alignas(4096) u64 buffers[MAX_SCRATCH];
static _Alignas(64) u64 dcbaa[3], segment[2];
static _Alignas(4096) u8 packets[6][512];
static u32 pos[7], done[6], lengths[6], stride, slot, retries;
static u32 event_size, interval;
static u64 bell, irq, op;

u32 pci(u32 index) {
    u32 value;
    __asm__ volatile("outl %0,%%dx" ::"a"(0x8000a000u + index), "d"(0xcf8));
    __asm__ volatile("inl %%dx,%0" : "=a"(value) : "d"(0xcfc));
    return value;
}

/* Expose three identity words from just the two radio-related functions.
 * A user instruction can never select a BAR, write config data or touch DMA. */
u32 radio_identity(u32 function, u32 reg) {
    if ((function != 0 && function != 3) || (reg != 0 && reg != 8 && reg != 44)) return ~0u;
    return pci((function << 8) | reg);
}

static void wait_reg(u64 addr, u32 mask, u32 expected, u32 code) {
    u64 start = ticks();
    while ((REG(addr, 0) & mask) != expected) {
        if (ticks() - start > LIMIT) stop(code);
        __asm__ volatile("pause");
    }
}

static void post(u32 pipe, u64 address, u32 size, u32 flags) {
    u32 i = pos[pipe]++, cycle = 1 ^ ((i >> 8) & 1);
    volatile struct trb *trb = &rings[pipe][i & 255];
    trb->address = address;
    trb->length = size;
    trb->flags = flags | cycle;
    if ((i & 255) == 254) {
        trb[1].address = (u64)rings[pipe];
        trb[1].length = 0;
        trb[1].flags = (6 << 10) | 2 | cycle;
        ++pos[pipe];
    }
}

static void ring(u32 pipe) {
    __asm__ volatile("mfence" ::: "memory");
    REG(bell, pipe ? slot * 4 : 0) = pipe;
}

static void poll(void) {
    volatile struct trb *e = &rings[6][pos[6] & 255];
    u32 flags = e->flags;
    if (!((flags ^ (pos[6] >> 8)) & 1)) return;
    u32 type = (flags >> 10) & 63, status = e->length >> 24, left = e->length & 0xffffff;
#ifdef TOUCH_BOOT
    if (drive_event(e)) type = 34; /* Already consumed by the release reader. */
#endif
    if (type == 33 || type == 32) {
        u32 pipe = type == 33 ? 0 : (flags >> 16) & 31;
        /* Defer a halted bulk IN endpoint to its reader. A command or
         * an OUT transfer can still be waiting for its own completion. */
        if (pipe == 5 && !done[5] && status == 4)
            done[5] = ~0u;
        else if (pipe >= 6 || done[pipe] || (status != 1 && !(pipe && status == 13)))
            stop(0x200000 | pipe << 8 | status);
        else {
            if (type == 33) slot = flags >> 24;
            if (left > lengths[pipe]) stop(0x202);
            done[pipe] = lengths[pipe] - left + 1;
        }
    } else if (type != 34)
        stop(0x20300 | type);
    ++pos[6];
    WIDE(irq, 24) = (u64)&rings[6][pos[6] & 255] | 8;
}

static void finish(u32 pipe) {
    ring(pipe);
    u64 start = ticks();
    while (!done[pipe]) {
        poll();
        if (ticks() - start > LIMIT) stop(0x210 + pipe);
    }
    done[pipe] = 0;
}

static void control(u32 setup, const u8 *src, u32 n) {
    u32 read = setup & 128;
    if (n > 512) stop(0x220);
    if (!read && n) copy(packets[1], src, n);
    u32 direction = !n ? 0 : read ? 3 : 2;
    post(1, setup | (u64)n << 48, 8, (2 << 10) | (1 << 6) | (direction << 16));
    if (n) post(1, (u64)packets[1], n, (3 << 10) | (read ? 1 << 16 : 0));
    post(1, 0, 0, (4 << 10) | (1 << 5) | (read ? 0 : 1 << 16));
    finish(1);
    __asm__ volatile("" ::: "memory");
}

void usb_control(const u8 *packet, u32 n) {
    control(0x20, packet, n);
}

void usb_send(const u8 *packet, u32 n) {
    if (!n || n > 512) stop(0x221);
    copy(packets[4], packet, n);
    post(4, (u64)packets[4], n, (1 << 10) | 32);
    finish(4);
}

static void receive(u32 ep) {
    lengths[ep] = ep == 3 ? event_size : 64;
    post(ep, (u64)packets[ep], lengths[ep], (1 << 10) | 32 | 4);
    ring(ep);
}

u32 usb_receive(u32 ep, u8 *packet) {
    poll();
    if (!done[ep]) return 0;
    if (done[ep] == ~0u) {
        /* Reset Endpoint with Transfer State Preserve. Reuse the same
         * single-packet IN descriptor, never resubmit a firmware write. */
        if (retries == 3) stop(0x200504);
        wait_reg((u64)out + stride * ep, 7, 2, 0x200504);
        done[ep] = 0;
        wait_ticks(ms(10u << retries++));
        post(0, 0, 0, (slot << 24) | (ep << 16) | (14 << 10) | (1 << 9));
        finish(0);
        ring(ep);
        health.retries++;
        return 0;
    }
    if (ep == 5) retries = 0;
    u32 n = done[ep] - 1;
    __asm__ volatile("" ::: "memory");
    copy(packet, packets[ep], n);
    done[ep] = 0;
    receive(ep);
    return n;
}

static void endpoint(u32 ep, u32 type) {
    u32 *p = (void *)(in + stride * (ep + 1));
    u32 size = ep == 3 ? event_size : 64;
    p[0] = ep == 3 ? interval << 16 : 0;
    p[1] = (size << 16) | (type << 3) | 6;
    p[2] = (u32)(u64)rings[ep] | 1;
    p[3] = (u64)rings[ep] >> 32;
    p[4] = size | (ep == 3 ? size << 16 : 0);
}

/* The port selects where to look. Only the returned Intel product ID
 * selects a version query and firmware family. */
static u32 product(const u8 *d) {
    if (d[0] != 18 || d[1] != 1 || d[7] != 64 || word(d + 8) != 0x8087) return 0;
    if ((d[4] || d[5] || d[6]) && (d[4] != 0xe0 || d[5] != 1 || d[6] != 1)) return 0;
    u32 id = word(d + 10);
    return id == 0x0033 || id == 0x0aaa ? id : 0;
}

static u32 interfaces(const u8 *d, u32 size) {
    if (size < 39 || size > 512 || d[0] != 9 || d[1] != 2 || word(d + 2) != size || !d[5])
        return 0x224;
    u32 mask = 0, match = 0;
    for (u32 i = 9; i < size; i += d[i]) {
        const u8 *p = d + i;
        if (p[0] < 2 || p[0] > size - i) return 0x225;
        if (p[1] == 4) {
            if (match) break;
            match = p[0] >= 9 && !p[2] && !p[3] && p[5] == 0xe0 && p[6] == 1 && p[7] == 1;
        }
        if (!match || p[1] != 5 || p[0] < 7) continue;
        u32 packet = word(p + 4);
        if (p[2] == 0x81 && p[3] == 3 && packet && packet <= 64 && p[6]) {
            event_size = packet;
            /* bInterval is in full-speed frames. Round down to a power
             * of two and convert to the xHCI microframe exponent. */
            interval = 3;
            for (u32 frames = p[6]; frames > 1; frames >>= 1) interval++;
            mask |= 1;
        }
        if (p[2] == 0x02 && p[3] == 2 && packet == 64) mask |= 2;
        if (p[2] == 0x82 && p[3] == 2 && packet == 64) mask |= 4;
    }
    return mask == 7 ? 0 : 0x226;
}

static void address(u32 port) {
    post(0, 0, 0, 9 << 10);
    finish(0);
    if (slot != 1) stop(0x222);
    REG(in, 4) = 3;
    REG(in, stride) = (1 << 27) | (1 << 20);
    REG(in, stride + 4) = port << 16;
    endpoint(1, 4);
    post(0, (u64)in, 0, (11 << 10) | (slot << 24));
    finish(0);
    wait_ticks(ms(10));
    control(0x01000680, 0, 18);
    u8 *d = packets[1];
    usb_product = product(d);
    if (!usb_product) stop(0x223);
    control(0x02000680, 0, 9);
    u32 size = word(d + 2);
    if (size < 39 || size > 512) stop(0x224);
    control(0x02000680, 0, size);
    u32 error = interfaces(d, size);
    if (error) stop(error);
    u32 config = d[5];
    REG(in, 4) = 0x39;
    REG(in, stride) = (5 << 27) | (1 << 20);
    endpoint(3, 7);
    endpoint(4, 2);
    endpoint(5, 6);
    post(0, (u64)in, 0, (12 << 10) | (slot << 24));
    finish(0);
    control((config << 16) | 0x0900, 0, 0);
    receive(3);
    receive(5);
}

static void legacy_handoff(u64 addr, u32 cap) {
    if (cap & (1u << 16)) {
        REG(addr, 0) = cap | (1u << 24);
        wait_reg(addr, 1u << 16, 0, 0x234);
    }
    /* USBLEGCTLSTS (xHCI 7.1.2). Mask legacy SMI enables and acknowledge
     * the three write-one-to-clear events after BIOS ownership is clear. */
    u32 keep = (7u << 1) | (255u << 5) | (7u << 17);
    REG(addr, 4) = (REG(addr, 4) & keep) | (7u << 29);
}

static void reset_controller(u64 addr) {
    REG(addr, 0) = 2;
    /* Intel needs at least 1 ms without any xHCI register access after
     * HCRST. Order the store before sampling the counter and allow 2 ms. */
    __asm__ volatile("mfence" ::: "memory");
    wait_ticks(ms(2));
    wait_reg(addr, 2, 0, 0x236);
    wait_reg(addr + 4, 1 << 11, 0, 0x237);
}

static u32 read_caps(u64 base, u32 port) {
    u32 length = REG(base, 0) & 255;
    if (length < 32 || (length & 3)) return 0x23c;
    op = base + length;
    usb_caps.hcs1 = REG(base, 4);
    usb_caps.hcs2 = REG(base, 8);
    usb_caps.pages = REG(op, 8);
    /* Reject absent MMIO before treating all ones as a large request. */
    if (!usb_caps.hcs1 || usb_caps.hcs1 == ~0u || usb_caps.hcs2 == ~0u ||
        usb_caps.pages == ~0u)
        return 0x23d;
    /* xHCI 5.3.4: Hi is bits 25:21, Lo is 31:27. Bit 26 is Restore. */
    usb_caps.count = ((usb_caps.hcs2 >> 21) & 31) * 32 + (usb_caps.hcs2 >> 27);
    if ((usb_caps.hcs1 >> 24) < port) return 0x23e;
    if (!(usb_caps.pages & 1)) return 0x23f;
    return 0;
}

static void prepare_scratch(void) {
    for (u32 i = 0; i < usb_caps.count; i++) buffers[i] = (u64)scratch[i];
    dcbaa[0] = usb_caps.count ? (u64)buffers : 0;
}

void usb_init(void) {
    u32 id = pci(0);
    phase("XHCI", id);
    if ((id != 0xa36d8086 && id != 0x7e7d8086 && id != 0x000d1b36) || (pci(8) >> 8) != 0x0c0330)
        stop(0x230);
    u32 port = id == 0x7e7d8086 ? 10 : 14;
    u32 bar = pci(16);
    if ((bar & 7) != 4) stop(0x231);
    u64 base = (bar & ~15u) | (u64)pci(20) << 32;
    if (!base || base >= (1ULL << 46)) stop(0x232);
    /* Firmware may have cleared the memory decoder on exit. Keep the
     * firmware-assigned BAR and only request bus mastering after reset. */
    u16 command = pci(4) | 2;
    __asm__ volatile("outw %%ax,%%dx" ::"a"(command), "d"(0xcfc) : "memory");
    u32 error = read_caps(base, port);
    if (error) stop(error);
    bell = base + (REG(base, 20) & ~3u);
    irq = base + (REG(base, 24) & ~31u) + 32;
    stride = REG(base, 16) & 4 ? 64 : 32;
    for (u32 off = REG(base, 16) >> 16, i = 0; off && i < 64; i++) {
        u32 cap = REG(base, off * 4);
        if ((cap & 255) == 1) legacy_handoff(base + off * 4, cap);
        if (!(cap & 0xff00)) break;
        off += (cap >> 8) & 255;
    }
    REG(op, 0) = 0;
    wait_reg(op + 4, 1, 1, 0x235);
    reset_controller(op);
    command = pci(4) | 6;
    __asm__ volatile("outw %%ax,%%dx" ::"a"(command), "d"(0xcfc) : "memory");
    prepare_scratch();
    dcbaa[1] = (u64)out;
#ifdef TOUCH_BOOT
    REG(op,56) = (usb_caps.hcs1 & 255) > 1 ? 2 : 1;
#else
    REG(op,56) = 1;
#endif
    WIDE(op, 48) = (u64)dcbaa;
    WIDE(op, 24) = (u64)rings[0] | 1;
    segment[0] = (u64)rings[6];
    segment[1] = 256;
    REG(irq, 8) = 1;
    WIDE(irq, 24) = segment[0];
    WIDE(irq, 16) = (u64)segment;
    REG(op, 0) = 1;
    wait_reg(op + 4, 1, 0, 0x238);
    /* The test host can model either internal device. Only touch the
     * recorded root port on a physical machine. */
    if (id == 0x000d1b36 && (REG(op, 0x400 + 9 * 16) & 1)) port = 10;
    u64 status = op + 0x400 + (port - 1) * 16;
    REG(status, 0) = 1 << 9;
    wait_reg(status, 1, 1, 0x239);
    wait_ticks(ms(200));
    phase("USB PORT", REG(status, 0));
    REG(status, 0) = (1 << 9) | 16;
    wait_reg(status, 18, 2, 0x23a);
    wait_ticks(ms(20));
    if (((REG(status, 0) >> 10) & 15) != 1) stop(0x23b);
    address(port);
    health.product = usb_product;
    health.buffers = usb_caps.count;
    for (u32 i = 0; i < 2; i++) {
        health.pci[i][0] = radio_identity(i * 3, 0);
        health.pci[i][1] = radio_identity(i * 3, 8);
        health.pci[i][2] = radio_identity(i * 3, 44);
    }
}
