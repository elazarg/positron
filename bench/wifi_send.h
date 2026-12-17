/* One read of the cached software section. Only queue 0, entry 0,
 * FIFO 7. The bytes, lengths and device addresses are fixed locally. */
static struct {
    u32 stage, before, baseline, after, id, sent, elapsed_us, faults;
    u32 sched, read, write, status, gp, cause, dma, error, reply[5];
} tx;

static void poke(u32 at,u32 v) { csr[0x444/4]=(at&0xfffff)|3u<<24; csr[0x44c/4]=v; }
static u32 closed(void) { return *(volatile u16 *)((u64)p[10]+2048)&0xfff; }
static u32 used(u32 i) { return ((volatile u32 *)p[10])[i]&0xfff; }

static void descriptor(void) {
    /* Wide header, sequence zero. NVM_ACCESS_CMD, cache read, type SW,
     * offset 0, length 4. No write operation or variable data. */
    volatile u32 *cmd=(void *)p[EXTRA+CMD], *tfd=(void *)p[EXTRA+TFD];
    cmd[0]=0x0188;
    cmd[1]=8;
    cmd[2]=1u<<16;
    cmd[3]=4u<<16;
    tfd[0]=1u<<24;
    tfd[1]=(u32)bus(CMD);
    tfd[2]=(bus(CMD)>>32)|(16u<<4);
    sync(cmd,64);
    sync(tfd,128);
}

static int admissible(void) {
    volatile u32 *alive=(void *)p[11];
    if (report.stage!=4 || report.at!=9 || vtd[7]>>30!=3 || vtd[0x34/4] ||
        (csr[GP]&0x19)!=9 || closed()!=2 || used(0)!=1 || used(1)!=2 ||
        (alive[0]&0x3fff)!=72 || alive[1]!=0xc0000001 || alive[2]!=0xcafe ||
        alive[3]!=46 || alive[4]!=0x7e3e4b69 || alive[12]!=0x817080) return 0;
    for (u32 j=0;j<COUNT;j++)
        if (p[6][(bus(j)>>12)&511]!=mapping(j)) return 0;
    return 1;
}

static void send(int kick) {
    tx.stage=1;
    if (!admissible()) return;
    tx.before=closed();
    tx.sched=prph(0xa02c00);
    if (tx.sched!=0x817080) return;
    descriptor();
    /* Clear the 31-queue scheduler's SRAM context, status and translation
     * area. The byte-count table for queue zero starts 1 KiB after CMD. */
    csr[0x410/4]=0x817080+0x600;
    for (u32 i=0x600;i<0x81c;i+=4) csr[0x418/4]=0;
    poke(0xa02c08,(bus(CMD)+1024)>>10);
    poke(0xa02e54,0);
    poke(0xa02d0c,1u<<19);
    poke(0xa02e48,prph(0xa02e48)&~1u);
    csr[0x460/4]=0;
    poke(0xa02c68,0);
    csr[0x410/4]=0x817080+0x600;
    csr[0x418/4]=0;
    csr[0x418/4]=0x00400040;
    poke(0xa02d0c,0x017f001f);
    poke(0xa02e54,1);
    poke(0xa02c10,1u<<7);
    csr[0x1de0/4]=0x80000008;
    csr[0x1e98/4]|=2;
    tx.stage=2;
    wait_ticks(5*tick);
    tx.baseline=closed();
    if (tx.baseline!=2 || vtd[0x34/4]) return;
    u64 start=ticks();
    tx.sent=kick;
    if (kick) csr[0x460/4]=1;
    while (closed()==2 && !vtd[0x34/4] && ticks()-start<200*tick) __asm__ volatile("pause");
    tx.elapsed_us=(ticks()-start)*1000/tick;
    tx.after=closed();
    tx.stage=3;
    tx.read=prph(0xa02c68);
    tx.write=prph(0xa02c18);
    tx.status=prph(0xa02d0c);
    tx.gp=csr[GP];
    tx.cause=csr[INTA];
    tx.dma=csr[FH];
    csr[0x40c/4]=0x0046f3e4;
    tx.error=csr[0x41c/4];
    if (tx.after!=3 || (tx.id=used(2))!=3) return;
    volatile u32 *r=(void *)p[13];
    for (u32 i=0;i<4;i++) tx.reply[i]=r[i];
    if ((r[0]&0x3fff)!=16 || (r[1]&~0x100u)!=0x88 || r[2]!=0x40000 || r[3]!=1) return;
    tx.reply[4]=r[4];
    tx.stage=4;
}
