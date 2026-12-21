#ifndef POSITRON_PORTABLE_PLATFORM_H
#define POSITRON_PORTABLE_PLATFORM_H
#include "efi.h"
#include "desktop.h"

struct display {
    struct graphics *gop;
    u32 width, height, scale, w, h, left, top;
    int direct;
};
struct machine {
    struct display screen;
    struct pointer *relative, *absolute;
    u32 random;
    int keyboard;
};
struct cursor {
    int x, y, shown, down;
    unsigned pressed, source;
};

struct line {
    char text[64];
    unsigned size;
};
void append(struct line *, const char *);
void digits(struct line *, u64, unsigned);
void discover(struct system *, struct machine *, struct inventory *);
int display_mode(struct display *, struct graphics *);
int graphics_view(const struct display *, const struct desktop *, const struct cursor *, int);
void text_view(struct output *, const struct desktop *);
unsigned hit(const struct desktop *, const struct display *, int, int);
void *interface(struct services *, void *, const struct guid *);
unsigned handles(struct services *, const struct guid *, void **, unsigned, unsigned *);
extern const struct guid pci_id, usb_id;
int boot_mouse(struct services *, void *image);
void watch_usb(struct services *);
int usb_changed(void);
int report(struct relative *);

#ifdef WITH_LAPTOPS
int specialized(struct system *, const struct machine *);
#endif
#endif
