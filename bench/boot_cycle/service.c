/* Temporary, signed USB maintenance companion. No disk operation in the
 * dashboard. A link loss calls PAUSE and the next START begins afresh. */
#include "usb.h"
#include "volume.h"
#include "slots.h"
#include "restart.h"

static u64 reset_at;
enum { SIGNED_HEADER=32768, PATCH, COMMIT, REBOOT, CLOSE, SELECT_USB };

static int start(struct service *api) {
    const struct boot_info *screen=(void *)(base+0x120f0);
    /* The new companion is bound to the portable package. Keep version
     * 86 reproducible for the already deployed service and recovery. */
#if POS_VERSION == 89
    if (screen->image_size<0x8be008 ||
        !same((const u8 *)(base+0x1206c),(const u8 *)"d6a85b17e624fa29",16)) return fail(1);
#elif POS_VERSION == 87
    if (screen->image_size<0x8be008 ||
        !same((const u8 *)(base+0x1206c),(const u8 *)"7d99ef0b660487db",16)) return fail(1);
#elif POS_VERSION == 86
    if (screen->image_size<0x8be008 || (
        !same((const u8 *)(base+0x1206c),(const u8 *)"632dfacf4b6ffea4",16) &&
        !same((const u8 *)(base+0x1206c),(const u8 *)"73a917944334767b",16) &&
        !same((const u8 *)(base+0x1206c),(const u8 *)"d6a85b17e624fa29",16))) return fail(1);
#else
#error Missing USB service layout
#endif
    ticket=*(struct ticket **)(base+0x8be000);
    if (!ticket || ticket->magic!=TICKET_MAGIC || !ticket->work || !ticket->running ||
        ticket->work==ticket->running || ticket->length<512 || ticket->length>WINDOW ||
        ticket->kind>KEEP_BOOT || (ticket->kind ? ticket->slot>=2 : ticket->slot!=RESCUE))
        return fail(2);
    report.slot=ticket->slot;
    report.sequence=ticket->sequence;
    report.kind=ticket->kind;
    report.length=ticket->length;
    report.expected_port=ticket->port;
    sha256(ticket->running,ticket->length,report.digest);
    copy(modulus,(const u8 *)(base+0x62140),256);
    if (!ticket->path_size || empty(ticket->binding,32)) return fail(3);
    report.reboot_blocked=current_boot(ticket,order_hash,&report.usb_first,&report.selected);
    report.method=method(screen,api->config(0));
    if (!report.method && !report.reboot_blocked) report.reboot_blocked=NO_RESET;
    if (!attach(ticket->port,api->clock) || !ready(api) || !partition(ticket) ||
        !find_file() || !snapshot()) return 0;
    report.phase=READY;
    return 1;
}

static int action(struct service *api,u32 op,const u8 *data,u32 n) {
    if (op==CLOSE && !n) {
        if (!release()) return -1;
        report.phase=STOPPED;
        return 0;
    }
    if (error) return -1;
    if (op==REBOOT && report.phase==SELECTED && n==32 && same(data,report.digest,32)) {
        report.phase=RESTARTING;
        reset_at=ticks()+1250*api->clock;
        return 0;
    }
    if (!allocated) return -1;
    if (op==SIGNED_HEADER && report.phase==READY && n && n<=312-received) {
        copy(incoming+received,data,n);
        received+=n;
        if (received==312) authorize();
        return 0;
    }
    if (op==PATCH && report.phase==RECEIVING && number(incoming+20)==TRIAL_BOOT &&
        n>4 && n-4<=report.total && number(data)<=report.total-(n-4)) {
        copy(ticket->work+number(data),data+4,n-4);
        return 0;
    }
    if (op==COMMIT && !n && report.phase==RECEIVING) {
        commit();
        return 0;
    }
    if (op==SELECT_USB && (report.phase==READY || report.phase==FINISHED) &&
        !report.reboot_blocked && n==32 && same(data,report.digest,32) &&
        unchanged() && release()) {
        int rc=select_usb(ticket,order_hash);
        if (rc) fail(rc);
        else {
            report.selected=1;
            report.phase=SELECTED;
        }
        return 0;
    }
    return -1;
}

int positron(struct service *api,u32 op,u32 page,u8 *dst,u32 n) {
    if (op==START) {
        if (page!=0x53564331 || !host(api)) return -1;
        if (!start(api)) release();
        return page;
    }
    if (op==PAUSE) { release(); report.phase=STOPPED; return 0; }
    if (op==TICK) {
        if (error || report.phase==STOPPED) return 0;
        if (report.phase==WRITING || report.phase==READING) advance();
        if (report.phase==RESTARTING && ticks()>=reset_at) {
            if ((*status&0x3c13)!=0x1003) fail(60);
            else fail(reset_boot(ticket,order_hash,report.method));
        }
        return 0;
    }
    if (op==ACTION) return action(api,page,dst,n);
    if (op!=REPORT) return -1;
    if (page==14 && n>=4) { store32(dst,POS_VERSION); return 4; }
    /* A separate reboot can follow a staged update, or a trial that has
     * already been consumed. Identify only verified, published headers. */
    if (page==25 && n>=64 && !error && (report.phase==READY || report.phase==FINISHED)) {
        for (u32 i=0;i<2;i++)
            for (u32 j=0;j<32;j++) dst[32*i+j]=report.role[i] ? installed[i][24+j] : 0;
        return 64;
    }
    if (page!=24 || n<sizeof(report)) return -1;
    report.fault=error;
    report.usb=port;
    report.disk_blocks=capacity;
    report.extents=extents_used;
    copy(dst,(const u8 *)&report,sizeof(report));
    return sizeof(report);
}
