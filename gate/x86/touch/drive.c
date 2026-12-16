/* A second xHCI slot only for a newly connected release stick. Share
 * command and event rings with the radio, never transfer or buffer rings. */
#include "../ble/seed.h"
struct trb;
static int drive_event(volatile struct trb *);
#include "../ble/usb.c"

static _Alignas(4096) u8 context[4096], device[4096], sector[512], wrapper[64];
static _Alignas(4096) volatile struct trb pipes[5][256];
static u32 index_[5], result, pending, disabled, serial, seen;
static u64 deadline, command_ticket;
u32 media_status;

static int drive_event(volatile struct trb *e) {
    u32 f = e->flags, type = (f>>10)&63;
    if (type == 33 && command_ticket && e->address == command_ticket) {
        command_ticket = 0;
        result = (e->length>>24) == 1 && f>>24 == 2 ? 1 : 2;
        return 1;
    }
    if (type != 32 || f>>24 != 2) return 0;
    if (pending && ((f>>16)&31) == pending)
        result = e->length == 0x01000000 ? 1 : 2;
    return 1;
}

static int wait_drive(u32 pipe) {
    result = 0;
    pending = pipe ? pipe : 32;
    __asm__ volatile("mfence" ::: "memory");
    REG(bell,pipe ? 8 : 0) = pipe;
    u64 start = ticks();
    while (!result && ticks()-start < ms(500)) poll();
    pending = 0;
    if (!result && !pipe) disabled = 1;
    return result == 1;
}
static int command_drive(u32 type) {
    command_ticket = (u64)&rings[0][pos[0]&255];
    post(0,type == 11 || type == 12 ? (u64)context : 0,0,(type<<10) | (type == 9 ? 0 : 2<<24));
    return wait_drive(0);
}
static void enqueue(u32 pipe, u64 data, u32 size, u32 flags) {
    u32 i = index_[pipe]++, cycle = 1 ^ ((i >> 8) & 1);
    volatile struct trb *t = &pipes[pipe][i & 255];
    t->address = data;
    t->length = size;
    t->flags = flags | cycle;
    if ((i & 255) == 254) {
        t[1].address = (u64)pipes[pipe];
        t[1].length = 0;
        t[1].flags = (6<<10) | 2 | cycle;
        index_[pipe]++;
    }
}
static int descriptor(u32 setup, u32 n) {
    enqueue(1, setup | (u64)n<<48, 8, (2<<10) | 64 | (n ? 3<<16 : 0));
    if (n) enqueue(1,(u64)sector,n,(3<<10) | (1<<16) | 4);
    enqueue(1,0,0,(4<<10) | 32 | (n ? 0 : 1<<16));
    return wait_drive(1);
}
static void configure(u32 ep, u32 size, u32 type) {
    u32 *p = (void *)(context + stride*(ep+1));
    p[1] = (size<<16) | (type<<3) | 6;
    p[2] = (u32)(u64)pipes[ep] | 1;
    p[3] = (u64)pipes[ep]>>32;
    p[4] = size;
}

/* Bulk-Only Transport. No storage write opcode, SCSI pass-through, or
 * external block number. TEST UNIT READY and single-sector READ(10). */
static int bulk(u32 pipe, u8 *bytes, u32 n) {
    enqueue(pipe,(u64)bytes,n,(1<<10)|32|4);
    return wait_drive(pipe);
}
static int disk_ready(void) {
    for (u32 i=0; i<4; i++) {
        for (u32 j=0; j<31; j++) wrapper[j]=0;
        REG(wrapper,0) = 0x43425355;
        REG(wrapper,4) = ++serial;
        wrapper[14] = 6;
        if (!bulk(4,wrapper,31) || !bulk(3,wrapper,13) ||
            REG(wrapper,0)!=0x53425355 || REG(wrapper,4)!=serial) return 0;
        if (!wrapper[12]) return 1;
        wait_ticks(ms(50));
    }
    return 0;
}
static int read_block(u32 lba) {
    for (u32 i=0; i<31; i++) wrapper[i]=0;
    REG(wrapper,0) = 0x43425355;
    REG(wrapper,4) = ++serial;
    REG(wrapper,8) = 512;
    wrapper[12]=128;
    wrapper[14]=10;
    wrapper[15]=0x28;
    for (u32 i=0; i<4; i++) wrapper[17+i] = lba >> (24-i*8);
    wrapper[23]=1;
    if (ticks()>deadline || !bulk(4,wrapper,31) || !bulk(3,sector,512) || !bulk(3,wrapper,13)) return 0;
    return REG(wrapper,0)==0x53425355 && REG(wrapper,4)==serial && !REG(wrapper,8) && !wrapper[12];
}
static u32 little(u8 *p) { return word(p) | word(p+2)<<16; }

/* FAT32 ESP at LBA 2048. Search one root cluster for POSITRON.LIV.
 * Walk the first FAT for data clusters. Cap traversal by signed format size. */
static u32 package(u8 *dst, u32 limit) {
    media_status = 6;
    if (!disk_ready() || !read_block(2048) || word(sector+11)!=512 || word(sector+510)!=0xaa55) return 0;
    u32 spc = sector[13], fat = 2048+word(sector+14), size = little(sector+36);
    u32 total = little(sector+32), root = little(sector+44);
    if (!spc || spc>128 || (spc & (spc-1)) || sector[16]!=2 || !size ||
        size>0x1000000 || total>0x40000000 || total+2048 <= fat+2*size) return 0;
    u32 base = fat+2*size, clusters = (2048+total-base)/spc, n = 0, cluster = 0;
    if (root<2 || root-2>=clusters) return 0;
    media_status = 7;
    for (u32 i=0; i<spc && !n; i++) {
        if (!read_block(base+(root-2)*spc+i)) return 0;
        for (u32 j=0; j<512; j+=32) {
            u8 *d = sector+j;
            if (!*d) return 0;
            if (d[11]&24 || little(d)!=0x49534f50 || little(d+4)!=0x4e4f5254 ||
                word(d+8)!=0x494c || d[10]!='V') continue;
            cluster = word(d+26) | word(d+20)<<16;
            n = little(d+28);
            break;
        }
    }
    if (!n || n>limit) return 0;
    media_status = 8;
    for (u32 done=0; done<n;) {
        if (cluster<2 || cluster-2>=clusters || cluster/128>=size) return 0;
        for (u32 j=0; j<spc && done<n; j++) {
            if (!read_block(base+(cluster-2)*spc+j)) return 0;
            u32 take = n-done < 512 ? n-done : 512;
            copy(dst+done,sector,take);
            done += take;
        }
        if (done<n) {
            if (!read_block(fat+cluster/128)) return 0;
            cluster = little(sector+4*(cluster%128)) & 0xfffffff;
        }
    }
    return n;
}

static int storage(u32 port, u32 speed) {
    dcbaa[2] = (u64)device;
    REG(context,4) = 3;
    REG(context,stride) = (1<<27) | speed<<20;
    REG(context,stride+4) = port<<16;
    configure(1,speed==4 ? 512 : 64,4);
    media_status = 3;
    if (!command_drive(11)) return 0;
    wait_ticks(ms(10));
    if (!descriptor(0x01000680,18) || sector[0]!=18 || sector[1]!=1) return 0;
    u32 id = little(sector+8);
    media_status = 4;
    if (id!=0x55a90781 && !(pci(0)==0x000d1b36 && id==0x000146f4)) return 0;
    if (!descriptor(0x02000680,9)) return 0;
    u32 n = word(sector+2);
    if (n<32 || n>512 || !descriptor(0x02000680,n) || sector[0]!=9 || sector[1]!=2) return 0;
    u32 size = speed==4 ? 1024 : 512, mask = 0, match = 0;
    for (u32 i=9; i+2<=n; i+=sector[i]) {
        u8 *p = sector+i;
        if (p[0]<2 || p[0]>n-i) return 0;
        if (p[1]==4) {
            if (match) break;
            match = p[0]>=9 && !p[2] && !p[3] && p[5]==8 && p[6]==6 && p[7]==80;
        }
        if (match && p[1]==5 && p[0]>=7 && p[3]==2 && word(p+4)==size)
            mask |= p[2]==0x81 ? 1 : p[2]==2 ? 2 : 0;
    }
    if (mask!=3) return 0;
    media_status = 5;
    REG(context,4) = 0x19;
    REG(context,stride) = (4<<27) | speed<<20;
    configure(3,size,6);
    configure(4,size,2);
    return command_drive(12) && descriptor(((u32)sector[5]<<16)|0x0900,0);
}

u32 removable(u8 *dst, u32 limit) {
    static u64 last;
    static u32 scanned;
    if (disabled || ticks()-last<ms(300) || (usb_caps.hcs1&255)<2) return 0;
    last = ticks();
    u32 attached = 0;
    for (u32 i=0; i<usb_caps.hcs1>>24 && i<32; i++)
        if (REG(op,0x400+16*i)&1) attached |= 1u<<i;
    u32 added = scanned ? attached & ~seen : 0;
    seen = attached;
    scanned = 1;
    if (!added || !limit) return 0;
    u32 port = __builtin_ctz(added)+1;
    u64 status = op+0x400+16*(port-1);
    media_status = 1;
    wait_ticks(ms(100));
    if (!(REG(status,0)&1)) return 0;
    if (!(REG(status,0)&2)) {
        REG(status,0) = (1<<9) | 16;
        wait_ticks(ms(80));
    }
    u32 speed = REG(status,0)>>10 & 15;
    if ((REG(status,0)&3)!=3 || (speed!=3 && speed!=4)) return 0;
    media_status = 2;
    for (u32 i=0; i<sizeof(context); i++) context[i]=device[i]=0;
    for (u32 i=0; i<5; i++) {
        index_[i]=0;
        for (u32 j=0; j<256; j++) pipes[i][j].flags=0;
    }
    if (!command_drive(9)) { disabled=1; return 0; }
    deadline = ticks()+ms(1700);
    u32 n = storage(port,speed) ? package(dst,limit) : 0;
    if (disabled || !command_drive(10)) { disabled=1; media_status=10; return 0; }
    return n;
}
