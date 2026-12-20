/* A signed record binds the destination slot, sequence, role, length and
 * complete image digest. Firmware consumes TRIAL. Only a fresh KEEP signature
 * for the running trial can make it permanent. */
#include "touch/verify.h"
u8 modulus[257];
void sha256(const u8 *p,u32 size,u8 *out) {
    ((void (*)(const u8 *,u32,u8 *))(base+0x81a0))(p,size,out);
}

static struct ticket *ticket;
static struct report {
    u32 phase, fault, usb, expected_port, disk_blocks, extents, reboot_blocked;
    u32 slot, sequence, kind, length;
    u32 persisted[2], role[2];
    u32 target, incoming, done, total, writes, syncs;
    u32 usb_first,selected,method;
    u8 digest[32];
} report;
_Static_assert(sizeof(report)<=BLOCK,"single status");
static u8 installed[2][512],incoming[512],order_hash[32];
static u32 received;
enum { IDLE, READY, RECEIVING, WRITING, READING, FINISHED, RESTARTING, STOPPED, SELECTED };

static int digest_matches(const u8 *data,u32 size,const u8 *expected) {
    u8 actual[32];
    sha256(data,size,actual);
    return same(actual,expected,32);
}
static int confirmed(void) {
    u32 i=ticket->slot;
    return i<2 && report.persisted[i]==ticket->sequence && report.role[i]==KEEP_BOOT &&
        same(installed[i]+24,report.digest,32);
}
static int snapshot(void) {
    if (!bound(ticket)) return 0;
    for (u32 i=0;i<2;i++) {
        if (!file_sector(512*(i+1))) return 0;
        copy(installed[i],SECTOR,512);
        if (envelope(SECTOR,i) && verified_release(SECTOR)) {
            report.persisted[i]=number(SECTOR+8);
            report.role[i]=number(SECTOR+20);
        }
    }
    if (ticket->kind==KEEP_BOOT && !confirmed()) return fail(39);
    return 1;
}

static int unchanged(void) {
    if (!bound(ticket)) return 0;
    for (u32 i=0;i<2;i++)
        if (!file_sector(512*(i+1)) || !same(SECTOR,installed[i],512)) return fail(40);
    return 1;
}

/* Accept sparse changes in a separate RAM buffer. No disk writes here.
 * Recovery may never overwrite a known-good slot just because Esc was used. */
static int authorize(void) {
    u32 slot=number(incoming+16), role=number(incoming+20);
    u32 size=number(incoming+12), seq=number(incoming+8);
    if (!envelope(incoming,slot) || !verified_release(incoming)) return fail(41);
    if (role==KEEP_BOOT) {
        if (ticket->kind!=TRIAL_BOOT || slot!=ticket->slot || seq!=ticket->sequence ||
            size!=ticket->length || !same(incoming+24,report.digest,32) ||
            !empty(installed[slot],512) || seq<=report.persisted[1-slot]) return fail(42);
    } else {
        if ((ticket->kind==TRIAL_BOOT && !confirmed()) || seq<=ticket->sequence ||
            seq<=report.persisted[0] || seq<=report.persisted[1] ||
            same(incoming+24,report.digest,32) || slot==ticket->slot ||
            (ticket->kind==0 && (report.role[0]==KEEP_BOOT || report.role[1]==KEEP_BOOT)) ||
            (!ticket->kind && slot!=0) ||
            report.role[0]==TRIAL_BOOT || report.role[1]==TRIAL_BOOT) return fail(43);
        u32 prefix=size<ticket->length ? size : ticket->length;
        copy(ticket->work,ticket->running,prefix);
        for (u32 i=prefix;i<size;i++) ticket->work[i]=0;
    }
    report.phase=RECEIVING;
    report.incoming=seq;
    report.total=size;
    report.target=slot;
    return 1;
}

/* Only the chosen slot's header or payload is writable. Every SCSI write
 * is bounded here again. Never accept an LBA or transfer length over BLE. */
static int write_slot(u32 pos,u32 n,const u8 *data) {
    u32 slot=report.target;
    if (slot>=2 || !n || n>4096) return fail(44);
    u32 header=512*(1+slot), start=payload(slot);
    if (pos==header && n==512) {
        if (data!=incoming && data) return fail(44);
    } else if (number(incoming+20)!=TRIAL_BOOT || !data || pos<start ||
               pos-start>WINDOW-n || slot==ticket->slot) return fail(44);
    u32 size=n, b=locate(pos,&size);
    if (!b || size!=n) return fail(44);
    for (u32 i=0;i<n;i++) SECTOR[i]=data ? data[i] : 0;
    if (!transport(0x2a,b,n)) return 0;
    report.writes++;
    return 1;
}
static int sync_disk(void) {
    if (!transport(0x35,0,0)) return 0;
    report.syncs++;
    return 1;
}

static int commit(void) {
    if (!unchanged()) return 0;
    if (number(incoming+20)==KEEP_BOOT) {
        report.phase=READING;
        return 1;
    }
    if (!digest_matches(ticket->work,report.total,incoming+24)) return fail(45);
    /* Test cache synchronization before changing anything. Retire the older
     * inactive record durably before the first new payload sector. */
    if (!sync_disk()) return 0;
    u32 header=(1+report.target)*512;
    if (!empty(installed[report.target],512) &&
        (!write_slot(header,512,0) || !sync_disk() ||
         !file_sector(header) || !empty(SECTOR,512))) return fail(46);
    for (u32 i=0;i<512;i++) installed[report.target][i]=0;
    report.phase=WRITING;
    return 1;
}

/* One bounded transfer per turn. A cancelled operation can leave only an
 * unpublished payload, or a fully validated, signed one-shot record. */
static int advance(void) {
    u32 slot=report.target, pos=report.done, n=report.total-pos;
    if (!n || pos>=report.total || slot>=2) return fail(47);
    if (n>4096) n=4096;
    u32 offset=payload(slot)+pos;
    u32 block=locate(offset,&n);
    if (!block) return fail(47);
    if (report.phase==WRITING) {
        if (!write_slot(offset,n,ticket->work+pos)) return 0;
    } else {
        const u8 *expected=number(incoming+20)==KEEP_BOOT ? ticket->running : ticket->work;
        if (!transport(0x28,block,n) || !same(SECTOR,expected+pos,n)) return fail(48);
    }
    report.done+=n;
    if (report.done!=report.total) return 1;
    if (report.phase==WRITING) {
        if (!sync_disk()) return 0;
        report.phase=READING;
        report.done=0;
        return 1;
    }
    u32 header=(slot+1)*512;
    if (!unchanged() || !write_slot(header,512,incoming) || !sync_disk() ||
        !file_sector(header) || !same(SECTOR,incoming,512)) return fail(49);
    copy(installed[slot],incoming,512);
    report.persisted[slot]=report.incoming;
    report.role[slot]=number(incoming+20);
    report.phase=FINISHED;
    return 1;
}
