/* Borrow only slot 2 of the measured receiver. Slot 1 keeps servicing BLE.
 * The receiver's permanent sector page and CBW are the only data buffers
 * offered for DMA. No runtime bank or caller-supplied pointer is mapped. */
#include "touch/pad.h"
#include "../../tools/boot_cycle/format.h"

static u64 base;
static u32 borrowed,allocated,serial,port,error,old_media,drive_phase;
static volatile u32 *status;
#define AT(T,off) (*(volatile T *)(base+(off)))
#define SECTOR ((u8 *)(base+0x6fc000))
#define CBW ((u8 *)(base+0x6fd000))
#define BUSY AT(u8,0x2ef024)
#define COMMAND ((int (*)(u32))(base+0xf340))
#define STORAGE ((int (*)(u32,u32))(base+0xf490))
#define BULK ((int (*)(u32,u8 *,u32))(base+0x10070))

static int fail(u32 code) {
    if (!error) error=code;
    return 0;
}
static int host(struct service *api) {
    base=(u64)api->hardware-0x2dc9b8;
    if ((u64)api->config!=base+0xd190 || (u64)api->point!=base+0x6220 ||
        ((const struct boot_info *)(base+0x120f0))->image_base!=base) return 0;
    u32 id=api->config(0),lo=api->config(16);
    u64 bar=(lo&~15u) | (u64)api->config(20)<<32, op=AT(u64,0x2e7018);
    u32 n=AT(u8,0x2e705b), stride=AT(u32,0x2e7000);
    return (id==0xa36d8086 || id==0x000d1b36) && (api->config(4)&6)==6 &&
        (lo&7)==4 && bar && bar<1ull<<46 && op-bar>=32 && op-bar<256 && !(op&3) &&
        AT(u32,0x2e7004)==1 && AT(u8,0x2e7058)>=2 && n && n<=32 &&
        (stride==32 || stride==64);
}

static int release(void) {
    if (!borrowed) return 1;
    drive_phase=AT(u32,0x2ef02c);
    if (AT(u64,0x2f8048) || (allocated && !COMMAND(10))) {
        AT(u32,0x2ef02c)=10;
        error=18; /* Uncertain ownership. Leave slot 2 quarantined. */
        return 0;
    }
    AT(u32,0x2ef02c)=old_media;
    allocated=borrowed=BUSY=0;
    return 1;
}

/* Select a single already-enabled SuperSpeed device on the boot port.
 * storage() verifies the SanDisk VID/PID (or the QEMU device on QEMU),
 * interface and bulk endpoints before accepting it. */
static int attach(u32 expected,u64 clock) {
    if (BUSY || AT(u64,0x2f8048) || AT(u32,0x2f8054)) return fail(10);
    u32 n=AT(u8,0x2e705b);
    for (u32 i=0;i<n;i++) {
        volatile u32 *s=(void *)(AT(u64,0x2e7018)+0x400+16*i);
        if ((*s&0x3c11)!=0x1001) continue;
        if (port) return fail(11);
        port=i+1;
        status=s;
    }
    if (!port || port!=expected || (*status&0x3c13)!=0x1003) return fail(12);
    old_media=AT(u32,0x2ef02c);
    borrowed=BUSY=1;
    /* Port enabled does not imply address zero after firmware or an earlier
     * claim. Reset this port alone before Address Device. */
    *status=(1<<9)|16;
    u64 start=ticks();
    while ((*status&0x13)!=3 && ticks()-start<250*clock)
        __asm__ volatile("pause");
    wait_ticks(20*clock);
    if ((*status&0x3c13)!=0x1003) return fail(22);
    for (u32 i=0;i<0x8000;i+=8) AT(u64,0x2f0000+i)=0;
    if (!COMMAND(9)) { borrowed=0; return fail(13); } /* Preserve BUSY. */
    allocated=1;
    if (!STORAGE(port,4)) return fail(14);
    return 1;
}

/* Bulk-only transport. A failed transfer never falls through to a new
 * command. A CHECK CONDITION is retried only during TEST UNIT READY. */
static int transport(u32 op,u32 lba,u32 bytes) {
    if (!allocated || error || (*status&0x3c13)!=0x1003 || bytes>4096 ||
        (bytes&511 && op!=0x25)) return fail(15);
    for (u32 j=0;j<31;j++) CBW[j]=0;
    store32(CBW,0x43425355);
    store32(CBW+4,++serial);
    store32(CBW+8,bytes);
    CBW[12]=(op==0x25 || op==0x28) ? 128 : 0;
    CBW[14]=op ? 10 : 6;
    CBW[15]=op;
    store32(CBW+17,__builtin_bswap32(lba));
    CBW[23]=bytes/512;
    if (!BULK(4,CBW,31) || (bytes && !BULK(CBW[12] ? 3 : 4,SECTOR,bytes)) ||
        !BULK(3,CBW,13) || number(CBW)!=0x53425355 || number(CBW+4)!=serial ||
        number(CBW+8) || CBW[12]>1) return fail(16);
    if (!CBW[12]) return 1;
    return op ? fail(17) : 0;
}

static u32 capacity;
static int ready(struct service *api) {
    for (u32 i=0;i<4;i++) {
        if (transport(0,0,0)) {
            if (!transport(0x25,0,8)) return 0;
            capacity=__builtin_bswap32(number(SECTOR))+1;
            return (capacity>=70000 && __builtin_bswap32(number(SECTOR+4))==512) || fail(19);
        }
        if (error) return 0;
        wait_ticks(50*api->clock);
    }
    return fail(20);
}
static int read_one(u32 block) {
    if (block>=capacity) return fail(21);
    return transport(0x28,block,512);
}
