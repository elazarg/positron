/* Generation 13 only. Continue queue zero after the verified slot-zero
 * NVM read. No caller-supplied command bytes, addresses or channels. */
#include "wifi_live.h"

static volatile u64 (*p)[512];
#include "wifi_queues.h"

/* The receiver publishes scratch pages [0,count) once at xHCI setup.
 * Use only the gap before the remapping tables at page 48. */
enum { RESET=8, GP=9, FIRST=34, CAP=(48-FIRST)*4096 };
static u8 *records;
static u8 *storage(u64 tables,u32 usb_pages) {
    return usb_pages<=FIRST ? (u8 *)(tables-CAP) : 0;
}
static volatile u32 *csr;
static u64 tick;
static struct {
    u32 stage, error, next, consumed, last, bytes, faults, gp;
    u32 chains, regulatory, sections, records, stored, complete, stopped, ignored;
    u32 valid24, active24, papd, tx_power, largest, packed;
} result;
static u32 closed(void) { return p[10][256]&0xfff; }
static u32 id(u32 i) { return ((volatile u32 *)p[10])[i]&0xfff; }
static u64 entry(u32 i) { return (i<4 ? (u64)p[11+i] : bus(i-4)) | (i+1); }

static void start(struct service *api) {
    u32 board=0;
    p=(void *)locate(api,&board);
    if (!p || board!=1 || !space(api) || vtd[7]>>30!=3 ||
        *(volatile u64 *)(vtd+8)!=(u64)p) return;
    const struct owner *o=(void *)p[TABLES];
    if (o->magic!=MAGIC || o->state!=QUARANTINED || o->root!=(u64)p ||
        o->requester!=WIFI || o->device!=(u64)p[8] || o->page!=(u64)p[7]) return;
    u32 bar=api->config(0x310);
    if ((bar&0x3fff)!=4 || api->config(0x314) || bar<0x80000000 || bar>=0xfec00000 ||
        (api->config(0x304)&6)!=6) return;
    csr=(void *)(u64)(bar&~15u);
    (void)flush, (void)command, (void)faults;
    if (csr[0x28/4]!=0x312) return;
    tick=api->clock;
    result.stage=1; /* From here a stop is possible, even on refusal. */
    records=storage((u64)p,*(volatile u32 *)((u64)api->hardware-0x2dc9b8+0x2e7064));
    if (!records) return;
    volatile u32 *a=(void *)p[11], *r=(void *)p[13];
    if ((a[0]&0x3fff)!=72 || a[12]!=0x817080 || closed()!=3 || id(0)!=1 || id(1)!=2 || id(2)!=3 ||
        a[1]!=0xc0000001 || a[2]!=0xcafe || a[3]!=46 || a[4]!=0x7e3e4b69 ||
        (r[0]&0x3fff)!=16 || (r[1]&~0x100u)!=0x88 ||
        r[2]!=0x40000 || r[3]!=1 || r[4]!=0x1135) return;
    for (u32 j=0;j<COUNT;j++)
        if (p[6][(bus(j)>>12)&511]!=mapping(j)) return;
    for (u32 j=0;j<8;j++) if (p[8][j]!=entry(j)) return;
    for (u32 j=8;j<=14;j++) {
        if (j==TABLES) continue;
        u64 addr=(u64)p[j];
        if (p[6][(addr>>12)&511]!=(addr|(j==8 ? 1u : 3u))) return;
    }
    result.consumed=3;
    result.stage=2;
}

static int ready(void) {
    result.faults=vtd[0x34/4];
    result.gp=csr[GP];
    return !result.faults && vtd[7]>>30==3 && (result.gp&0x08000019)==0x08000009;
}

/* Descriptor n points at its own cache line below the scheduler table.
 * All lengths include the wide header except the header's own size field. */
static void submit(u32 n,u32 op,u32 size,u32 x,u32 y,u32 z) {
    volatile u32 *c=(void *)p[EXTRA+CMD], *d=(void *)p[EXTRA+TFD];
    c+=16*n;
    d+=32*n;
    c[0]=n<<16|0x100|op;
    c[1]=size;
    c[2]=x;
    c[3]=y;
    c[4]=z;
    u64 addr=bus(CMD)+64*n;
    d[0]=1u<<24;
    d[1]=(u32)addr;
    d[2]=(addr>>32)|((size+8)<<4);
    sync(c,64);
    sync(d,128);
    csr[0x460/4]=n+1;
    result.next=n;
}

/* Keep typed calibration records outside DMA memory, including the group
 * numbers embedded in PAPD and TX power data. Never expose them over BLE. */
static int save(volatile u32 *r,u32 len) {
    u32 header=r[2], type=header&65535, size=header>>16;
    if (len<8 || size<2 || size>len-8 || (type!=1 && type!=2 && type!=4 && type!=5) ||
        result.stored+4+size>CAP) return 0;
    if (type==4 || type==5) {
        u32 group=r[3]&65535;
        if (group>=32) return 0;
        if (type==4) result.papd|=1u<<group;
        else result.tx_power|=1u<<group;
    }
    if (size>result.largest) result.largest=size;
    u8 *dst=records+result.stored;
    put(dst,type);
    put(dst+2,size);
    for (u32 i=0;i<size;i++) dst[4+i]=((volatile u8 *)(r+3))[i];
    result.stored+=4+size;
    result.sections|=1u<<type;
    result.records++;
    return 1;
}

/* A 9560 buffer holds one or more complete frames at 64-byte boundaries. */
static int consume(volatile u32 *r,u32 offset,u32 n,u32 op,u32 section,u32 limit,int *ack) {
    u32 len=r[0]&0x3fff, h=r[1], code=h&255;
    result.last=h;
    result.bytes=len+4;
    if (len<4 || len>4092-offset || code==2) return 3;
    if (!(h>>31)) {
        if (*ack || (h&~0x100u)!=(n<<16|op)) return 4;
        if (op==0x88) {
            if (len<12 || r[3]!=section || (r[2]&65535) ||
                r[2]>>16>limit || (r[2]>>16)+12!=len || len<16) return 5;
            if (section==12) result.chains=(r[4]>>24)&0x33;
            else {
                /* First fourteen extended NVM channels, including
                 * the ThinkPad trial's 2412 MHz peer. No transmissions. */
                if (len<12+28) return 5;
                result.regulatory=len-12;
                for (u32 j=0;j<14;j++) {
                    u32 flags=(r[4+j/2]>>(16*(j%2)))&9;
                    if (flags&1) result.valid24|=1u<<j;
                    if (flags==9) result.active24|=1u<<j;
                }
            }
        }
        *ack=1;
    } else if ((h&65535)==0x6b) {
        if (op!=0x6a || !save(r,len)) return 6;
    } else if ((h&65535)==4) {
        if (op!=0x6a || result.complete) return 7;
        result.complete=1;
    } else result.ignored++;
    return 0;
}

/* Queue positions never wrap in this trial. Repost a full group only
 * after draining all eight buffers, including asynchronous events. */
static int receive(u32 n,u32 op,u32 section,u32 limit) {
    u64 start=ticks();
    int ack=0;
    while (ticks()-start<(op==0x6a ? 2000 : 200)*tick) {
        if (!ready()) return 1;
        u32 i=result.consumed, end=closed(), slot=i%8;
        if (end==i) { __asm__ volatile("pause"); continue; }
        if (end<i || end>i-slot+8 || i>=128 || id(i)!=slot+1) return 2;
        volatile u32 *r=(void *)p[slot<4 ? 11+slot : EXTRA+slot-4];
        for (u32 offset=0;offset<4096;) {
            volatile u32 *frame=r+offset/4;
            u32 start=frame[0];
            if (offset && (!start || start==0x55550000)) break;
            int error=consume(frame,offset,n,op,section,limit,&ack);
            if (error) return error;
            if (offset) result.packed++;
            offset+=(result.bytes+63)&~63u;
        }
        /* Do not mistake an old tail for another frame on the next lap. */
        for (u32 j=0;j<1024;j+=16) r[j]=0;
        result.consumed++;
        if (slot==7 && i<127) {
            for (u32 j=0;j<8;j++) p[8][i+1+j]=entry(j);
            sync(p[8]+i+1,64);
            csr[0x1c80/4]=i+9;
        }
        if (ack && (op!=0x6a || result.complete)) return ready() ? 0 : 1;
    }
    return 8;
}

static void advance(u32 n) {
    result.error=1;
    if (!ready()) return;
    if (n<=2) {
        u32 section=n==1 ? 12 : 3, size=n==1 ? 8 : 512;
        submit(n,0x88,8,section<<16,size<<16,0);
        result.error=receive(n,0x88,section,size);
    } else {
        u32 chains=result.chains;
        if (!(chains&3) || !(chains&0x30)) { result.error=9; return; }
        /* Pinned 46.7e3e4b69 TLVs: PHY_SKU at 652, INIT default
         * calibration at 559804. Mask each chain against the board. */
        if (n==3) submit(n,0x98,4,chains&3,0,0);
        else submit(n,0x6a,12,0x18|(chains<<16),0x1f8e51db,1);
        result.error=receive(n,n==3 ? 0x98 : 0x6a,0,0);
    }
    if (!result.error) result.stage++;
}

static void quiet(void) {
    csr[RESET]|=0x200;
    int failed=wait(csr+RESET,0x100,0x100,tick) || csr[RESET]==~0u;
    csr[RESET]|=0x80;
    wait_ticks(6*tick);
    csr[GP]&=~12u;
    result.stopped=failed ? 2 : 1;
    if (!failed) ((struct owner *)p[TABLES])->state=STOPPED;
}

int positron(struct service *api,u32 op,u32 n,u8 *dst,u32 size) {
    if (op==START) { start(api); return 0; }
    if (op==ACTION) return -1;
    if (op!=REPORT) return 0;
    if (n==14 && size>=4) { put(dst,POS_VERSION); put(dst+2,0); return 4; }
    if (n<24 || n>29 || size<sizeof(result)) return -1;
    if (result.stage && !result.stopped) {
#if POS_VERSION == 63
        /* Stop locally before replying to the calibration request. The
         * operator might lose Bluetooth during the radio's calibration. */
        if (n>=25 && n<=28 && !result.error && result.stage==n-23) {
            advance(n-24);
            if (n==28 || result.error) n=29;
        }
        if (n==29) { quiet(); result.faults=vtd[0x34/4]; }
#else
        if (n==29) { quiet(); result.faults=vtd[0x34/4]; }
        else if (!result.error && n>=25 && result.stage==n-23) advance(n-24);
#endif
    }
    copy(dst,(const u8 *)&result,sizeof(result));
    return sizeof(result);
}
