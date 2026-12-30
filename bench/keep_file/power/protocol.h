/* The signed editor lends the child only the digest of its last verified file.
 * Set detached before asking firmware to release the boot volume. */
#define OFF_MAGIC 0x3146464f45544f4eULL
struct shutdown {
    u64 magic;
    u8 digest[32];
    u32 detached, checked;
};
struct reset_table {
    struct header header;
    void *prior[10];
    void (*reset)(u32, u64, u64, const void *);
};
OFFSET(reset_table, reset, 104);
static inline int available(struct reset_table *r) {
    return r && r->header.signature == 0x56524553544e5552ULL && r->header.size >= sizeof(*r) &&
           r->reset;
}
