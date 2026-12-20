/* A single USB device directly on a root port, one MBR partition.
 * Refuse a generic USB class, another port, a different partition, another
 * file, multi-instance paths, and boxes booted from internal media. */
#ifndef POS_BOOT_PATH_H
#define POS_BOOT_PATH_H
#include "format.h"
static inline int path_end(const u8 *p) {
    return number(p)==0x0004ff7f;
}
static inline int boot_partition(struct ticket *t,const u8 *p,u32 cap) {
    u32 at=0,usb=0;
    if (!p || cap<4 || cap>PATH_CAP) return 0;
    while (at<=cap-4) {
        u32 len=word(p+at+2),type=word(p+at);
        if (len<4 || len>cap-at || p[at]==127) return 0;
        if (type==0x0503 && len==6 && !usb && p[at+5]==0) {
            usb=p[at+4]+1;
        } else if (type==0x0104 && len==42 && usb) {
            const u8 *hd=p+at;
            if (cap-at<46 || !path_end(hd+42) ||
                number(hd+4)!=1 || number(hd+8)!=2048 || number(hd+12) ||
                !number(hd+16) || number(hd+20) || !number(hd+24) ||
                !empty(hd+28,12) || hd[40]!=1 || hd[41]!=1) return 0;
            t->disk=number(hd+24);
            t->sectors=number(hd+16);
            t->port=usb;
            t->path_size=at+46;
            t->path=p;
            return 1;
        } else if (usb || p[at]>2 || !p[at]) return 0;
        at+=len;
    }
    return 0;
}

/* BootCurrent's EFI_LOAD_OPTION may end at this exact USB node, name the
 * partition, or name the removable loader on it. No description matching. */
static inline int boot_option(const struct ticket *t,const u8 *data,u32 n) {
    if (!t->path || t->path_size<52 || t->path_size>PATH_CAP || n<12 ||
        !(number(data)&1) || (number(data)&0x1f00)) return 0;
    u32 len=word(data+4), pos=6;
    while (pos+2<=n && word(data+pos)) pos+=2;
    if (pos+2>n || len<4 || len>n-pos-2) return 0;
    const u8 *p=data+pos+2;
    len-=4;
    if (!path_end(p+len)) return 0;
    u32 whole=t->path_size-4, usb=whole-42;
    if (len==usb) return same(p,t->path,usb);
    if (len<whole || !same(p,t->path,whole)) return 0;
    if (len==whole) return 1;
    p+=whole;
    len-=whole;
    static const u16 path[]=u"\\EFI\\BOOT\\BOOTX64.EFI";
    if (len!=4+sizeof(path) || word(p)!=0x0404 || word(p+2)!=len) return 0;
    for (u32 i=0;i<sizeof(path)/2;i++) {
        u32 c=word(p+4+2*i);
        if (c>='a' && c<='z') c-=32;
        if (c!=path[i]) return 0;
    }
    return 1;
}
#endif
