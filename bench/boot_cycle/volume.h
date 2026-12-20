/* Validate the changing physical location of one fixed-size file. The two
 * FATs must agree throughout. Support fragmented media, bound every walk
 * and reject repeated clusters, including overlaps with the root directory. */
enum { FILE_BLOCKS=FILE_BYTES/512, MAX_EXTENTS=256, FIRST=2048 };
struct extent { u32 block, count; };
static struct extent extents[MAX_EXTENTS];
static u32 spc, data_start, fat_start, fat_sectors, clusters, extents_used;
static u32 roots[32], cached;
static u8 table_copy[512];

static int valid_cluster(u32 c) { return c>=2 && c-2<clusters; }
static u32 data_block(u32 c) { return data_start+(c-2)*spc; }
static u32 next_cluster(u32 c) {
    u32 block=fat_start+c/128;
    if (cached!=block) {
        if (!read_one(block)) return 0;
        copy(table_copy,SECTOR,512);
        if (!read_one(block+fat_sectors) || !same(SECTOR,table_copy,512)) {
            fail(32);
            return 0;
        }
        cached=block;
    }
    return number(table_copy+4*(c%128))&0xfffffff;
}

static int partition(const struct ticket *t) {
    if (capacity<=FIRST || !read_one(0) || number(SECTOR+440)!=t->disk || word(SECTOR+510)!=0xaa55 ||
        SECTOR[450]!=12 || number(SECTOR+454)!=FIRST || number(SECTOR+458)!=t->sectors ||
        !empty(SECTOR+462,48) || t->sectors>capacity-FIRST || !read_one(FIRST))
        return fail(30);
    spc=SECTOR[13];
    u32 reserved=word(SECTOR+14);
    fat_sectors=number(SECTOR+36);
    if (word(SECTOR+11)!=512 || !spc || spc>128 || (spc&(spc-1)) ||
        reserved<3 || SECTOR[16]!=2 || word(SECTOR+17) || word(SECTOR+19) ||
        word(SECTOR+22) || number(SECTOR+28)!=FIRST || number(SECTOR+32)!=t->sectors ||
        !fat_sectors || fat_sectors>0x200000 || number(SECTOR+40) || number(SECTOR+44)!=2 ||
        !same(SECTOR+71,(const u8 *)"POSITRON   FAT32   ",19) || word(SECTOR+510)!=0xaa55 ||
        reserved+fat_sectors*2>=t->sectors) return fail(31);
    fat_start=FIRST+reserved;
    data_start=fat_start+fat_sectors*2;
    clusters=(t->sectors+FIRST-data_start)/spc;
    return (clusters>=65525 && clusters<=0xfffffee && clusters+2<=fat_sectors*128 &&
        (next_cluster(1)&0xc000000)==0xc000000) || fail(31);
}

static int find_file(void) {
    u32 file=0,root=2,end=0;
    for (u32 k=0;k<32;k++) {
        if (!valid_cluster(root)) return fail(33);
        for (u32 j=0;j<k;j++) if (roots[j]==root) return fail(33);
        roots[k]=root;
        /* The end of the directory entries can precede the end of its
         * cluster chain. Reserve the whole chain against file overlap. */
        for (u32 block=0;!end && block<spc;block++) {
            if (!read_one(data_block(root)+block)) return 0;
            for (u32 i=0;i<512;i+=32) {
                u8 *d=SECTOR+i;
                if (!d[0]) { end=1; break; }
                if (!same(d,(const u8 *)"POSBOOT UPD",11)) continue;
                if (file || (d[11]&0xdf) || number(d+28)!=FILE_BYTES) return fail(34);
                file=word(d+26) | word(d+20)<<16;
                if (!valid_cluster(file)) return fail(34);
            }
        }
        root=next_cluster(root);
        if (root>=0xffffff8) goto found;
    }
    return fail(33);
found:
    if (!file) return fail(34);
    for (u32 pos=0;pos<FILE_BLOCKS;pos+=spc) {
        if (!valid_cluster(file)) return fail(35);
        for (u32 k=0;k<32 && roots[k];k++) if (file==roots[k]) return fail(35);
        u32 b=data_block(file);
        for (u32 j=0;j<extents_used;j++)
            if (b>=extents[j].block && b-extents[j].block<extents[j].count) return fail(35);
        if (extents_used && b==extents[extents_used-1].block+extents[extents_used-1].count)
            extents[extents_used-1].count+=spc;
        else {
            if (extents_used==MAX_EXTENTS) return fail(36);
            extents[extents_used++]=(struct extent){b,spc};
        }
        file=next_cluster(file);
    }
    return file>=0xffffff8 || fail(35);
}

/* Requests stop at a physical extent boundary. A malformed or missing map
 * cannot make a request fall through to block zero. */
static u32 locate(u32 offset,u32 *bytes) {
    if (offset%512 || !*bytes || *bytes%512 || *bytes>4096 ||
        offset>FILE_BYTES-*bytes) return 0;
    u32 at=offset/512;
    for (u32 i=0;i<extents_used;i++) {
        struct extent e=extents[i];
        if (at<e.count) {
            if (*bytes>(e.count-at)*512) *bytes=(e.count-at)*512;
            return e.block+at;
        }
        at-=e.count;
    }
    return 0;
}
static int file_sector(u32 offset) {
    u32 n=512, b=locate(offset,&n);
    return (b && read_one(b)) || fail(37);
}
static int bound(const struct ticket *t) {
    u8 digest[32];
    for (u32 i=0;i<2;i++) {
        if (!file_sector(i*(FILE_BYTES-512))) return 0;
        sha256(SECTOR,512,digest);
        if (!same(digest,t->binding,32)) return fail(38);
    }
    return 1;
}
