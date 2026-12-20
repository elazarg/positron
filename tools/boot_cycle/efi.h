/* UEFI 2.10, x64 ABI. Name the calls used here, check offsets at build time. */
#ifndef POS_BOOT_EFI_H
#define POS_BOOT_EFI_H
#include "format.h"
struct guid { u32 a; u16 b,c; u8 d[8]; };
struct table { u64 signature; u32 version,size,crc,reserved; };
struct runtime_services {
    struct table head;
    void *time_and_memory[6];
    u64 (*get)(const u16 *,const struct guid *,u32 *,u64 *,void *);
    void *next;
    u64 (*set)(const u16 *,const struct guid *,u32,u64,const void *);
    void *count;
    void (*reset)(u32,u64,u64,const void *);
};
static const struct guid variables={
    0x8be4df61,0x93ca,0x11d2,{0xaa,0x0d,0x00,0xe0,0x98,0x03,0x2b,0x8c}
};
static inline int runtime_ok(const struct runtime_services *rt) {
    return rt && rt->head.signature==0x56524553544e5552ULL &&
        rt->head.size>=sizeof(*rt) && rt->get && rt->set && rt->reset;
}

struct services {
    struct table head;
    void *other[16];
    u64 (*handle)(void *,const struct guid *,void **);
    void *protocols[5];
    u64 (*load)(u8,void *,const u8 *,void *,u64,void **);
    u64 (*start)(void *,u64 *,u16 **);
    void *exit;
    u64 (*unload)(void *);
    void *leave, *count;
    u64 (*stall)(u64);
};
struct text { void *reset; u64 (*show)(struct text *,const u16 *); };
struct input { void *reset; u64 (*read)(struct input *,u16 *); };
struct system_table {
    struct table head;
    void *vendor;
    u32 revision;
    void *input_handle;
    struct input *input;
    void *output_handle;
    struct text *output;
    void *error_handle,*error;
    struct runtime_services *rt;
    struct services *bs;
};
struct loaded {
    u32 revision;
    void *parent,*system,*device,*path,*reserved;
    u32 options_size;
    void *options;
};
struct file {
    u64 revision;
    u64 (*open)(struct file *,struct file **,const u16 *,u64,u64);
    u64 (*close)(struct file *);
    void *remove;
    u64 (*read)(struct file *,u64 *,void *);
    u64 (*write)(struct file *,u64 *,const void *);
    void *position;
    u64 (*seek)(struct file *,u64);
    void *info,*set;
    u64 (*flush)(struct file *);
};
struct volume { u64 revision; u64 (*open)(struct volume *,struct file **); };
#define OFFSET(s,f,o) _Static_assert(__builtin_offsetof(struct s,f)==o,#s "." #f)
OFFSET(runtime_services,get,72);
OFFSET(runtime_services,set,88);
OFFSET(runtime_services,reset,104);
OFFSET(services,handle,152);
OFFSET(services,load,200);
OFFSET(services,start,208);
OFFSET(services,stall,248);
OFFSET(system_table,rt,88);
OFFSET(system_table,bs,96);
OFFSET(loaded,device,24);
OFFSET(loaded,options,56);
OFFSET(file,read,32);
OFFSET(file,seek,56);
OFFSET(file,flush,80);
#endif
