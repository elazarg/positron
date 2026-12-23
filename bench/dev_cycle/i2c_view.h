/* Development map only. Ask firmware for existing bus relationships and
 * PCI configuration. Never submit an I2C request or take an interface. */
#include "../../gate/x86/i2c_pad/route.h"

static const char *claim(void *handle) {
    pad_info_fn info = (pad_info_fn)firmware->maintenance[0];
    pad_free_fn drop = (pad_free_fn)firmware->pool[1];
    struct pad_open_info *list = 0;
    u64 n = 0;
    if (!info || !drop || info(handle, &pad_io_id, &list, &n) || (n && !list)) return "UNKNOWN";
    unsigned bits = 0;
    for (u64 j = 0; j < n && j < 128; ++j) bits |= list[j].attributes;
    if ((list && drop(list)) || n > 128) return "UNKNOWN";
    return bits & 32 ? "EXCLUSIVE" : bits & 16 ? "BOUND" : bits & 8 ? "CHILD" : "NO CLAIM";
}

static unsigned address_on(void *host, void *child) {
    struct pad_catalog *c = interface(firmware, host, &pad_enum_id);
    struct pad_endpoint *e = interface(firmware, child, &pad_io_id);
    if (!c || !c->next || !e || !e->id) return 0;
    const struct pad_device *d = 0;
    unsigned result = 0;
    for (unsigned i = 0; i <= 64; ++i) {
        if (c->next(c, &d)) return 0;
        if (!d) return result;
        if (!d->id) return 0;
        if (d->index != e->index || d->revision != e->revision) continue;
        unsigned j = 0;
        while (j < 16 && ((const u8 *)d->id)[j] == ((const u8 *)e->id)[j]) ++j;
        if (j == 16) {
            if (result || d->count != 1 || !d->addresses || !*d->addresses || *d->addresses > 127) return 0;
            result = *d->addresses;
        }
    }
    return 0;
}

static const char *pci_power(struct pci *p) {
    u32 reg;
    if (p->read(p,2,4,1,&reg) || !(reg & (1u << 20)) || p->read(p,2,0x34,1,&reg)) return "?";
    u64 seen = 0;
    for (unsigned at = reg & 255; at >= 64 && !(at & 3); at = (reg >> 8) & 255) {
        u64 bit = 1ULL << (at >> 2);
        if ((seen & bit) || p->read(p,2,at,1,&reg)) break;
        seen |= bit;
        if ((reg & 255) == 1) {
            if (at > 248 || p->read(p,1,at+4,1,&reg) || (u16)reg == 0xffff) break;
            const char *states[] = {"D0", "D1", "D2", "D3hot"};
            return states[reg & 3];
        }
    }
    return "?";
}

static int i2c_view(void) {
    static void *devices[512];
    void *io[64], *host[32], *catalog[32];
    unsigned partial = 0, w = machine.screen.w, h = machine.screen.h;
    unsigned n = handles(firmware,&pad_io_id,io,64,&partial);
    unsigned buses = handles(firmware,&pad_host_id,host,32,&partial);
    unsigned tables = handles(firmware,&pad_enum_id,catalog,32,&partial);
    unsigned links[64] = {0};
    pad_info_fn info = (pad_info_fn)firmware->maintenance[0];
    pad_free_fn drop = (pad_free_fn)firmware->pool[1];
    for (unsigned b = 0; b < buses; ++b) {
        struct pad_open_info *list = 0;
        u64 count = 0;
        if (!info || !drop || !host[b] || info(host[b],&pad_host_id,&list,&count) || (count && !list)) {
            partial = 1;
            continue;
        }
        if (count > 128) partial = 1;
        for (u64 j = 0; j < count && j < 128; ++j)
            if (list[j].attributes & 8)
                for (unsigned i = 0; i < n; ++i)
                    if (io[i] == list[j].controller) links[i] = links[i] ? 33 : b+1;
        if (list && drop(list)) partial = 1;
    }
    rect(0,0,w,h,BG);
    logo(14,7);
    text(&s,57,12,2,WHITE,"POSITRON");
    label(184,16,CYAN,"I2C INVENTORY   /   READ ONLY");
    rect(16,37,w-32,1,EDGE);
    struct line totals = {0};
    append(&totals,"Endpoints  "); digits(&totals,n,0);
    append(&totals,"      Hosts  "); digits(&totals,buses,0);
    append(&totals,"      Catalogs  "); digits(&totals,tables,0);
    label(16,52,WHITE,totals.text);
    unsigned y = 78, step = (h-176)/10;
    label(16,y,CYAN,"HOST"); label(95,y,CYAN,"ADDRESS"); label(210,y,CYAN,"INDEX");
    label(350,y,CYAN,"OWNERSHIP");
    if (!n) label(16,y+step,SOFT,partial ? "Endpoint list incomplete." : "No I2C endpoints reported by firmware.");
    for (unsigned i=0; i<n; ++i) {
        if (i==5 || !io[i]) { partial=1; break; }
        unsigned row = y+(i+1)*step, b = links[i];
        void *bus = b && b<=buses ? host[b-1] : 0;
        struct pad_endpoint *e = interface(firmware,io[i],&pad_io_id);
        struct line index = {0}, address = {0};
        unsigned a = bus ? address_on(bus,io[i]) : 0;
        if (a) { append(&address,"0x"); digits(&address,a,2); }
        if (e) digits(&index,e->index,8);
        if (bus) decimal(&s,16,row,b); else label(16,row,SOFT,"?");
        label(95,row,WHITE,a ? address.text : "?");
        label(210,row,WHITE,e ? index.text : "?");
        label(350,row,WHITE,claim(io[i]));
    }
    y += 5*step + 24;
    label(16,y,CYAN,"SERIAL BUS PCI"); label(210,y,CYAN,"VENDOR / DEVICE"); label(350,y,CYAN,"POWER"); label(490,y,CYAN,"HOST");
    unsigned all=handles(firmware,&pci_id,devices,512,&partial), shown=0;
    for (unsigned i=0; i<all; ++i) {
        struct pci *p = devices[i] ? interface(firmware,devices[i],&pci_id) : 0;
        u64 seg,bus,dev,fn; u32 data[3];
        if (!p || !p->read || p->read(p,2,0,3,data) || (u16)data[0]==0xffff) { partial=1; continue; }
        if ((data[2]>>16)!=0x0c80) continue;
        if (shown==5 || !p->location || p->location(p,&seg,&bus,&dev,&fn)) { partial=1; break; }
        struct line path={0}, id={0};
        digits(&path,seg,4); append(&path,":"); digits(&path,bus,2); append(&path,":");
        digits(&path,dev,2); append(&path,"."); digits(&path,fn,1);
        digits(&id,data[0]&65535,4); append(&id,":"); digits(&id,data[0]>>16,4);
        unsigned row=y+(++shown)*step;
        label(16,row,WHITE,path.text); label(210,row,WHITE,id.text); label(350,row,WHITE,pci_power(p));
        for (unsigned j=0; j<buses; ++j)
            if (host[j]==devices[i]) decimal(&s,490,row,j+1);
    }
    if (!shown) label(16,y+step,SOFT,"No PCI class 0C80 reported.");
    if (partial) label(w-97,16,AMBER,"PARTIAL");
    label(16,h-51,SOFT,"Power is for the controller. No pad request sent.");
    rect(16,h-32,w-32,1,EDGE);
    label(16,h-20,CYAN,"I   Pointer trace"); label(177,h-20,SOFT,"R   Rescan");
    label(w-129,h-20,CYAN,"ESC   Return to map");
    return present(&machine.screen,0);
}
