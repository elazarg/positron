/* The station has one slot for a public archive. A read asks for
 * at most four blocks in one 16 KiB window. Only the whole archive has a receipt. */
enum { BOOK_PAGE=24, WINDOWS=64, BOOK_BYTES=WINDOWS*OBJECT, READ_LIMIT=384 };
enum { RECEIPT_LIMIT=RETRY_LIBRARY ? 3 : 2 };
_Static_assert(BOOK_PAGE+BOOK_BYTES/4096<=DATA && BOOK_BYTES==(1u<<20),
               "handbook must precede firmware paging");
static struct {
    u8 label[8], id[32], digest[32];
    u32 length, commits;
    u8 tag[32];
} receipt;
_Static_assert(sizeof(receipt)==112,"receipt wire format");
static struct {
    u32 windows, blocks, commits, sends, seen, missed, hash_us, receipt_us;
} book;
static u8 receipt_hash[32];

static u8 *handbook(void) { return (void *)p[BOOK_PAGE]; }

static u32 transfer_body(u8 *b) {
    if (object.kind==POLL) {
        copy(b,(const u8 *)&receipt,sizeof(receipt));
        return sizeof(receipt);
    }
    copy(b,(const u8 *)"POS1READ",8);
    put(b+8,transfer.down);
    put(b+10,book.windows);
    erase(b+12,28);
    mac256(b+40,object.key,b,40);
    return 72;
}

static int transfer_packet(const volatile u8 *b,u32 n) {
#if RETRY_LIBRARY
    if (duplicate_reply(b,n)) { transfer.duplicates++; return 1; }
#endif
    if (n!=76 && n!=76+PART) return 0;
    u8 head[76],tag[32];
    for (u32 j=0;j<76;j++) head[j]=b[j];
    u32 part=word(head+8), window=word(head+10);
    if (n==76) {
        if (object.kind!=POLL || !book.commits || part!=(LIBRARY ? receipt.commits : 1) || window ||
            !same_bytes(head,(const u8 *)"POS1SEEN",8) ||
            !key_equal(head+12,receipt_hash,32)) return 0;
        mac256(tag,object.key,head,44);
        if (!key_equal(tag,head+44,32)) return 0;
        object.receipt=1;
        return 1;
    }
    if (object.kind!=NEXT || book.commits || window>=WINDOWS || part>=PARTS ||
        !same_bytes(head,(const u8 *)"POS1PAGE",8) ||
        !key_equal(head+12,receipt.digest,32)) return 0;
    if (window<book.windows || (window==book.windows && (transfer.down&(1u<<part)))) {
        transfer.duplicates++;
        return 1;
    }
    if (window!=book.windows || !(object.goal&(1u<<part))) return 0;
    u8 *dest=handbook()+window*OBJECT+part*PART;
    for (u32 j=0;j<PART;j++) dest[j]=b[76+j];
    block_tag(tag,head,dest);
    if (!key_equal(tag,head+44,32)) return 0;
    transfer.down|=1u<<part;
    book.blocks++;
    return 1;
}

/* A positive device stop precedes this restore. The immutable bundle
 * was compared with the complete cache at startup. The loader verifies
 * the digest of the complete restored cache again. */
static void restore_handbook(void) {
    copy(handbook(),original+(BOOK_PAGE-16)*4096,BOOK_BYTES);
    sync(handbook(),BOOK_BYTES);
}
