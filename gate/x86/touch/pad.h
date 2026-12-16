#include "../ble/seed.h"

/* Only public device identifiers, never addresses, AML or keyboard data. */
extern struct pad_info {
    u32 bus[4], flags, tables;
    u8 names[6][8];
} info;
u32 pci(u32 index);

/* Boot services, the radio, session authentication and local takeover
 * remain resident. Release images use this position-independent ABI. */
struct service {
    struct pad_info *hardware;
    u64 clock;
    void (*point)(u32,u32);
    u32 (*config)(u32);
    void (*type)(u8);
};
enum operation { START, TICK, AUX, KEY, PAUSE, ACTION, REPORT };
typedef int runtime(struct service *, u32, u32, u8 *, u32);
runtime positron;
