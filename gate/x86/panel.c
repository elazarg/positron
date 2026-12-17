#include "platform.h"
extern struct boot_info second;
extern u32 primary_philips, secondary_philips;
extern void paint_panel(volatile u32 *, u32, u32, u32, u32, u32, u64, u32, u32);

static void paint(const struct boot_info *b, u32 stage, u64 value, u32 philips) {
    paint_panel((volatile u32 *)b->framebuffer, b->width, b->height, b->stride,
                b->format, stage, value, philips, second.framebuffer ? 2 : 1);
}

void display(const struct boot_info *b, u32 stage, u64 value) {
    paint(b, stage, value, primary_philips);
    if (second.framebuffer) paint(&second, stage, value, secondary_philips);
}
