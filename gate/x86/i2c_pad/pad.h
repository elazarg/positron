/* A powered HID endpoint already assigned to this owner. The caller supplies
 * its descriptor register, activation lifetime and data-ready notifications. */
#ifndef POSITRON_I2C_PAD_H
#define POSITRON_I2C_PAD_H
#include "../boot.h"

/* Prefix of EFI_I2C_IO_PROTOCOL and a synchronous request of up to two
 * operations. The protocol instance selects the device, never a guessed bus. */
struct pad_op { u32 flags, length; u8 *buffer; };
struct pad_request { u64 count; struct pad_op ops[2]; };
struct pad_io {
    u64 (*queue)(const struct pad_io *, u64, void *, struct pad_request *, u64 *);
};

enum { PAD_CONTACTS = 10, PAD_MAX = 256, PAD_DESC = 2048 };
struct pad_field { unsigned bit, width, high; };
struct pad_finger { struct pad_field tip, confidence, id, x, y; };
struct pad_layout {
    unsigned id, bytes, fingers, mode_id, switches;
    struct pad_finger slot[PAD_CONTACTS];
    struct pad_field count, button;
};
struct pad_state {
    struct pad_io *io;
    struct pad_layout layout;
    unsigned command, data, maximum, original, original_switches, restore, ready;
    unsigned tracking, finger, blocked, down, candidate;
    int x, y, start_x, start_y, fraction_x, fraction_y;
    u64 since;
    u8 buffer[PAD_DESC];
};
struct pad_event { int dx, dy, down, tap; };
enum { PAD_CANCEL = -1, PAD_IDLE, PAD_EVENT };

int pad_describe(struct pad_layout *, const u8 *, unsigned);
/* Initially zero the state. A failed close retains the restoration obligation. */
int pad_open(struct pad_state *, struct pad_io *, unsigned descriptor_register);
int pad_close(struct pad_state *);
/* Read once per ready signal. CANCEL discards any incomplete click. */
int pad_read(struct pad_state *, u64 milliseconds, struct pad_event *);
#endif
