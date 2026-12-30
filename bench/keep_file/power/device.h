/* Exact virtual profile used by the QEMU-only keyboard studies. */
#ifdef LARGE_QEMU
enum { USB_BLOCKS = 120126720, PARTITION_BLOCKS = 120124608 };
#else
enum { USB_BLOCKS = 81920, PARTITION_BLOCKS = 77824 };
#endif
static int fixture_device(const struct ticket *t) {
    const u8 *p = t->path;
    return t->path_size == 70 && t->disk == 0x042feb41 && t->sectors == PARTITION_BLOCKS &&
           number(p) == 0x000c0102 && number(p + 4) == 0x0a0341d0 && !number(p + 8) &&
           number(p + 12) == 0x00060101 && !p[16] && p[17] == 20 && t->port == 1;
}
