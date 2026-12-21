/* Optional UEFI first stage. All file opens use our loaded device. An
 * untouched recovery dashboard is the last choice even if both slots fail. */
#include "efi.h"
#include "path.h"
#include "touch/verify.h"

static const struct guid loaded_id={0x5b1b31a1,0x9562,0x11d2,{0x8e,0x3f,0,0xa0,0xc9,0x69,0x72,0x3b}};
static const struct guid fs_id={0x964e5b22,0x6459,0x11d2,{0x8e,0x39,0,0xa0,0xc9,0x69,0x72,0x3b}};
static const struct guid path_id={0x09576e91,0x6d3f,0x11d2,{0x8e,0x39,0,0xa0,0xc9,0x69,0x72,0x3b}};
static const u16 update[]=u"\\POSBOOT.UPD", rescue[]=u"\\EFI\\POSITRON\\RESCUE.BIN";
extern const u8 rescue_hash[], marker_hash[];
static struct ticket ticket;
static struct volume *volume;
static struct system_table *system;
static void *parent,*device;
static u8 path[PATH_CAP],child_path[PATH_CAP+128],headers[2][512];
static u8 current[WINDOW],work[WINDOW];
static u32 path_size;

static void say(const u16 *message) {
    if (system->output && system->output->show) system->output->show(system->output,message);
}
static void *protocol(void *handle,const struct guid *id) {
    void *out=0;
    return system->bs->handle(handle,id,&out) ? 0 : out;
}
static struct file *open_file(const u16 *name,u64 mode) {
    struct file *root=0,*file=0;
    if (volume->open(volume,&root) || !root) return 0;
    u64 status=root->open(root,&file,name,mode,0);
    root->close(root);
    return status ? 0 : file;
}
static int read_file(const u16 *name,u32 start,u8 *dest,u32 n) {
    struct file *file=open_file(name,1);
    if (!file) return 0;
    u64 size=n;
    int ok=!file->seek(file,start) && !file->read(file,&size,dest) && size==n;
    return !file->close(file) && ok;
}
static int matches(const u8 *data,u32 size,const u8 *expected) {
    u8 digest[32];
    sha256(data,size,digest);
    return same(digest,expected,32);
}

/* Consume the signed one-shot record before StartImage. A crash, lost
 * radio or absent operator cannot cause the same trial on the next boot. */
static int consume(u32 slot) {
    u8 sector[512];
    u32 start=(1+slot)*512;
    if (!read_file(update,start,sector,512) || !same(sector,headers[slot],512)) return 0;
    struct file *file=open_file(update,3);
    if (!file) return 0;
    for (u32 i=0;i<512;i++) sector[i]=0;
    u64 size=512;
    int ok=!file->seek(file,start) && !file->write(file,&size,sector) && size==512 &&
        !file->flush(file);
    return !file->close(file) && ok && read_file(update,start,sector,512) && empty(sector,512);
}

static void launch(const u16 *file,u32 bytes) {
    /* Give LoadImage the actual source device and path. The firmware owns
     * image verification and mapping. Reject a child on any other handle. */
    u8 *tail=child_path+path_size-4;
    copy(child_path,path,path_size-4);
    put(tail,0x0404);
    put(tail+2,4+bytes);
    copy(tail+4,(const u8 *)file,bytes);
    store32(tail+4+bytes,0x0004ff7f);
    void *image=0;
    struct services *bs=system->bs;
    if (!bs->load(0,parent,child_path,current,ticket.length,&image) && image) {
        struct loaded *app=protocol(image,&loaded_id);
        if (app && app->device==device) {
            app->options=&ticket;
            app->options_size=sizeof(ticket);
            if (ticket.kind==TRIAL_BOOT) {
                if (!consume(ticket.slot)) { bs->unload(image); return; }
                say(u"POSITRON   Trying update once. Reboot to recover.\r\n");
            } else if (ticket.kind==KEEP_BOOT) say(u"POSITRON   Confirmed dashboard\r\n");
            else say(u"POSITRON   Base dashboard\r\n");
            bs->start(image,0,0);
            return;
        }
    }
    if (image) bs->unload(image);
}

static int slots(void) {
    u8 marker[512];
    if (!boot_partition(&ticket,path,path_size) ||
        !read_file(update,0,marker,512) || !matches(marker,512,marker_hash) ||
        !read_file(update,FILE_BYTES-512,marker,512) || !matches(marker,512,marker_hash) ||
        !read_file(update,512,(u8 *)headers,sizeof(headers))) return 0;
    copy(ticket.binding,marker_hash,32);
    ticket.boot=NO_BOOT;
    if (runtime_ok(system->rt)) {
        u16 id;
        u64 n=2;
        ticket.rt=system->rt;
        if (!ticket.rt->get(u"BootCurrent",&variables,0,&n,&id) && n==2)
            ticket.boot=id;
    }
    return 1;
}

static void select_slot(void) {
    u32 version[2]={0,0};
    for (u32 i=0;i<2;i++)
        if (envelope(headers[i],i) && verified_release(headers[i]))
            version[i]=number(headers[i]+8);
    if (version[0]==version[1]) return;
    /* Escape is also available after an operator-confirmed but bad build. */
    if (system->input && system->input->read && system->bs->stall) {
        say(u"POSITRON   Esc for base dashboard\r\n");
        for (u32 i=0;i<20;i++) {
            u16 key[2];
            if (!system->input->read(system->input,key) && (key[0]==23 || key[1]==27)) return;
            system->bs->stall(50000);
        }
    }
    for (u32 pass=0;pass<2;pass++) {
        u32 i=(version[1]>version[0])^pass;
        if (!version[i] || (pass && number(headers[i]+20)!=KEEP_BOOT)) continue;
        ticket.sequence=version[i];
        ticket.slot=i;
        ticket.length=number(headers[i]+12);
        ticket.kind=number(headers[i]+20);
        if (read_file(update,payload(i),current,ticket.length) &&
            matches(current,ticket.length,headers[i]+24))
            launch(update,sizeof(update));
    }
}

u64 efi_main(void *image,struct system_table *st) {
    system=st;
    parent=image;
    if (!st || !st->bs || !st->bs->handle || !st->bs->load || !st->bs->start ||
        !st->bs->unload) return 0x8000000000000002ULL;
    struct loaded *app=protocol(image,&loaded_id);
    if (app && (device=app->device) && (volume=protocol(device,&fs_id))) {
        const u8 *source=protocol(device,&path_id);
        while (source && path_size<=PATH_CAP-4) {
            u32 n=word(source+path_size+2);
            if (n<4 || n>PATH_CAP-path_size) break;
            int done=path_end(source+path_size);
            path_size+=n;
            if (!done) continue;
            copy(path,source,path_size);
            ticket.magic=TICKET_MAGIC;
            ticket.running=current;
            ticket.work=work;
            ticket.boot=NO_BOOT;
            if (slots()) select_slot();
            ticket.sequence=0;
            ticket.kind=0;
            ticket.slot=RESCUE;
            ticket.length=RESCUE_BYTES;
            if (read_file(rescue,0,current,RESCUE_BYTES) && matches(current,RESCUE_BYTES,rescue_hash))
                launch(rescue,sizeof(rescue));
            break;
        }
    }
#ifdef POSITRON_DRIVER
    /* A local workspace is still running if the dashboard could not start. */
    return 0x8000000000000001ULL;
#else
    say(u"POSITRON   Cannot load the base dashboard. Check USB media.\r\n");
    /* Do not return to firmware to try another disk after a media error. */
    for (;;) __asm__ volatile("hlt");
#endif
}
