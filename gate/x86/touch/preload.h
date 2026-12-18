/* Only stage a copy. The ordinary activate() verifies the owner's header,
 * generation and SHA-256 of the complete, bound program before START.
 * usb_programs.ENTRY is a little-endian offset and three 16-bit fields. */
extern const u8 catalog[];
static inline int stage_program(const u8 *p, u32 n) {
    if (live.trial || live.staged || n<HEADER) return -1;
    u32 version=number(p+8);
    if (version>=CATALOG_COUNT) return -1;
    const u8 *row=catalog+10*version;
    u32 start=number(row), size=word(row+4), pos=word(row+6), width=word(row+8);
    if (!size || size>BANK || size!=number(p+12) || n!=HEADER+width ||
        start<10*CATALOG_COUNT || start>CATALOG_SIZE || size>CATALOG_SIZE-start ||
        pos+width>size) return -1;
    copy(stage,p,HEADER);
    copy(stage+HEADER,catalog+start,size);
    copy(stage+HEADER+pos,p+HEADER,width);
    last_chunk=ticks();
    live.staged=HEADER+size;
    return 0;
}
