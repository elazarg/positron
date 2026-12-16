/* The operator schedules device transactions. Streaming runs locally. */
#include "pad.h"

extern int aux_send(u8 byte, u32 port);
extern u32 motion(const u8 *packet, int ps2);
extern u32 dw_transfer(volatile u32 *bar, u32 *words, u32 n, u8 *out);
static struct service *api;
static struct {
    u32 mode, error, bytes, packets, x, y, buttons, polls, bus, device, status, resets, ready, last_size;
} pad;
_Static_assert(sizeof(info) + sizeof(pad) <= BLOCK, "touch report too large");
static u8 descriptor[30], input[128], last[128], reports[1024], packet[3], layout[2];
static u32 used, report_size;
static volatile u32 *bar;
static u64 since;

static void pointer(u32 color) {
    for (u32 i = 0; i < 7; i++) {
        api->point(pad.y*256 + pad.x + i - 3, color);
        api->point((pad.y + i - 3)*256 + pad.x, color);
    }
}

static void move(u8 *p, int ps2) {
    u32 xy = motion(p, ps2);
    int x = pad.x + (short)xy, y = pad.y + (short)(xy >> 16);
    pointer(0x071521);
    pad.x = x < 3 ? 3 : x > 252 ? 252 : x;
    pad.y = y < 3 ? 3 : y > 124 ? 124 : y;
    pad.buttons = *p & 7;
    pad.packets++;
    pointer(pad.buttons ? 0x60e6ad : 0x61ddeb);
}

static void fail(u32 code) { pad.error = code; pad.mode = 0; }
static void mouse(u8 command) {
    if (!aux_send(0xd4,0x64) || !aux_send(command,0x60)) fail(1);
    since = ticks();
}
static void aux_input(u8 byte) {
    if (!pad.mode || pad.mode > 3) return;
    pad.bytes++;
    if (pad.mode < 3) {
        if (byte == 0xfe) return fail(6);
        if (byte == 0xfa && ++pad.mode == 2) mouse(0xf4);
    } else if (used || (byte & 8)) {
        packet[used++] = byte;
        if (used == 3) {
            if (!(packet[0] & 192)) move(packet,1);
            used = 0;
        }
    }
}

static int transfer(u32 reg, u32 writes, u8 *out, u32 reads) {
    static u32 commands[1029];
    commands[0] = pad.device;
    for (u32 i = 0; i < writes; i++) commands[i+1] = (reg >> (8*i)) & 255;
    for (u32 i = 0; i < reads; i++) commands[writes+i+1] = i || !writes ? 0x100 : 0x500;
    commands[writes+reads] |= 0x200;
    if ((pad.error = dw_transfer(bar,commands,writes+reads,out))) pad.mode = 0;
    return !pad.error;
}

static void probe(u32 bus, u32 profile) {
    u32 at = 0x800 + (bus << 8);
    pad.bus = bus;
    pad.device = profile ? 0x2c : 0x15;
    if (api->hardware->bus[bus] != 0xa3688086 + (bus << 16)) return fail(3);
    /* Cannon Lake 00:15.0/1 Serial IO apertures. Assign only a disabled,
     * unassigned function, with power on and no bus mastering. Never
     * relocate an existing mapping or write the status half of COMMAND. */
    u32 command = api->config(at+4) & 65535, high = api->config(at+20);
    u32 pm = api->config(at+0x84);
    if (pm & 3) {
        __asm__ volatile(".byte 0xee" :: "d"(0xcfc), "a"(pm & ~3u) : "memory");
        wait_ticks(api->clock*12);
        if (api->config(at+0x84) & 3) return fail(10);
    }
    u32 low = api->config(at+16);
    if (low == 4 && !high && !command && bus < 2) {
        __asm__ volatile(".byte 0xef" :: "d"(0xcfc), "a"(0xfe020000u + bus*8192) : "memory");
        low = api->config(at+16);
    }
    u64 base = (low & ~15u) | (u64)high<<32;
    if ((low & 0xfff) != 4 || base < 0x80000000 || base >= (1ULL<<46)) return fail(!base ? 9 : 8);
    if (!(api->config(at+4) & 2)) __asm__ volatile(".byte 0x66,0xef" :: "d"(0xcfc), "a"(command | 2) : "memory");
    if (!((pad.status = api->config(at+4) & 65535) & 2)) return fail(7);
    bar = (volatile u32 *)base;
    if (bar[0x204/4] < 3) bar[0x204/4] = 3;
    pad.resets = bar[0x204/4];
    if ((pad.resets & 3) != 3 || bar[0xfc/4] != 0x44570140 || bar[0x70/4] & 1) return fail(4);
    u8 d[30];
    if (!transfer(profile ? 32 : 1,2,d,30)) return;
    if (word(d) != 30 || word(d+2) != 256 || !word(d+4) || word(d+4) > sizeof(reports) ||
        word(d+10) < 5 || word(d+10) > sizeof(input) || !word(d+16) ||
        word(d+20) != (profile ? 0x06cb : 0x04f3)) return fail(5);
    copy(descriptor,d,30);
    pad.ready = 1;
}

static void poll(void) {
    if ((pad.mode == 1 || pad.mode == 2) && ticks()-since > api->clock*300) fail(2);
    if (pad.mode != 4 || ticks()-since < api->clock*12) return;
    since = ticks();
    pad.polls++;
    if (!transfer(0,0,input,word(descriptor+10))) return;
    u32 n = word(input);
    if (n < 5 || n > word(descriptor+10)) return;
    copy(last,input,n);
    pad.last_size = n;
    if (n >= layout[1]+3u && (!layout[0] || input[2] == layout[0])) move(input+layout[1],0);
}

static int command(u32 action, const u8 *p, u32 n) {
    if (action == 1 && n == 0) {
        pad.mode = 1;
        used = pad.error = 0;
        if (aux_send(0xa8,0x64)) mouse(0xf6);
        else fail(1);
    } else if (action == 2 && n == 2 && p[0] < 4 && p[1] < 2) {
        pad.mode = pad.ready = pad.error = pad.last_size = pad.resets = report_size = 0;
        probe(p[0],p[1]);
    } else if (pad.ready && action >= 3 && action <= 5 && !n) {
        pad.mode = pad.error = 0;
        if (action == 5) report_size = transfer(word(descriptor+6),2,reports,word(descriptor+4)) ? word(descriptor+4) : 0;
        else transfer(word(descriptor+16) | (action == 3 ? 0x08000000 : 0x01000000),4,input,0);
    } else if (pad.ready && action == 6 && n == 2 && p[1] >= 2 && p[1]+3u <= word(descriptor+10)) {
        copy(layout,p,2);
        pad.mode = 4;
        pad.error = 0;
    } else if (!action && !n) pad.mode = 0;
    else return -1;
    if (pad.mode) pointer(0x61ddeb);
    return 0;
}

static int report(u32 page, u8 *dst) {
    const u32 version = POS_VERSION;
    if (page == 14) { copy(dst,(const u8 *)&version,4); return 4; }
    if (page == 2) {
        copy(dst,(u8 *)api->hardware,sizeof(info));
        copy(dst+sizeof(info),(u8 *)&pad,sizeof(pad));
        return sizeof(info)+sizeof(pad);
    }
    if (page == 3 && pad.ready) { copy(dst,descriptor,30); return 30; }
    if (page == 4 && pad.ready && pad.last_size) { copy(dst,last,pad.last_size); return pad.last_size; }
    u32 start = (page-5)*BLOCK;
    if (start >= report_size) return -1;
    u32 n = report_size-start > BLOCK ? BLOCK : report_size-start;
    copy(dst,reports+start,n);
    return n;
}


int positron(struct service *services, u32 op, u32 index, u8 *data, u32 n) {
    api = services;
    switch (op) {
    case START:
        pad = (__typeof__(pad)){.x=128,.y=64};
        report_size = 0;
        break;
    case KEY: api->type(index); break;
    case PAUSE: pad.mode = 0; break;
    case TICK: poll(); break;
    case AUX: aux_input(index); break;
    case ACTION: return command(index,data,n);
    case REPORT: return report(index,data);
    default: return -1;
    }
    return 0;
}
