#ifndef POSITRON_X86_BOOT_H
#define POSITRON_X86_BOOT_H

typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;
typedef unsigned long long u64;

/* The gate keeps no firmware handles or callable services. */
struct boot_info {
    u64 framebuffer;
    u32 width, height;
    u32 stride;                /* pixels per row, including padding */
    u32 format;                /* bytes in memory: 0 RGBx, 1 BGRx */
    u64 conventional_pages;    /* 4 KiB pages in the final EFI map */
    u32 descriptors;
    u64 image_base, image_size;
};

_Noreturn void gate_main(const struct boot_info *boot);

#endif
