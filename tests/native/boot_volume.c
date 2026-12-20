/* A small, sparse FAT32 model. Every access must be a read within it. */
#include <assert.h>
#include <stdlib.h>
#include <string.h>
#include "format.h"

enum { START=2048, RESERVED=32, FAT=600, DATA=START+RESERVED+2*FAT, SIZE=76000 };
static u8 SECTOR[512], mbr[512], bpb[512], root_entry[512], fat[FAT*512];
static u32 capacity, fault, corrupt, marker;
static int fail(u32 code) { if (!fault) fault=code; return 0; }
_Noreturn void stop(u32 code) { (void)code; abort(); }
static int read_one(u32 block) {
    assert(block<capacity);
    if (block==0) copy(SECTOR,mbr,512);
    else if (block==START) copy(SECTOR,bpb,512);
    else if (block>=START+RESERVED && block<DATA) {
        copy(SECTOR,fat+((block-START-RESERVED)%FAT)*512,512);
        if (block==corrupt) SECTOR[3]^=1;
    } else if (block==DATA) copy(SECTOR,root_entry,512);
    else {
        assert(block>DATA);
        memset(SECTOR,0,512);
        if (block==marker) SECTOR[0]=1;
    }
    return 1;
}
#include "volume.h"

static struct ticket t;

static void link_cluster(u32 c,u32 next) { store32(fat+4*c,next); }
static void format(void) {
    cached=extents_used=fault=corrupt=marker=0;
    memset(roots,0,sizeof(roots));
    capacity=SIZE;
    t=(struct ticket){.disk=0x11223344,.sectors=SIZE-START};
    memset(mbr,0,sizeof(mbr));
    store32(mbr+440,t.disk); mbr[450]=12;
    store32(mbr+454,START); store32(mbr+458,t.sectors); put(mbr+510,0xaa55);
    memset(bpb,0,sizeof(bpb));
    put(bpb+11,512); bpb[13]=1; put(bpb+14,RESERVED); bpb[16]=2;
    store32(bpb+28,START); store32(bpb+32,t.sectors);
    store32(bpb+36,FAT); store32(bpb+44,2);
    memcpy(bpb+71,"POSITRON   FAT32   ",19); put(bpb+510,0xaa55);
    memset(root_entry,0,sizeof(root_entry));
    memcpy(root_entry,"POSBOOT UPD",11);
    root_entry[11]=32;
    put(root_entry+26,3);
    store32(root_entry+28,FILE_BYTES);
    memset(fat,0,sizeof(fat));
    link_cluster(1,0xfffffff);
    link_cluster(2,0xfffffff);
    for (u32 c=3;c<FILE_BLOCKS+2;c++) link_cluster(c,c+1);
    link_cluster(FILE_BLOCKS+2,0xfffffff);
    u8 zeros[512]={0};
    sha256(zeros,512,t.binding);
}

static int scan(void) { return partition(&t) && find_file() && bound(&t); }

static void reject(u32 reason) {
    assert(!scan() && fault==reason);
    format();
}

int main(void) {
    format();
    assert(scan() && !fault && extents_used==1);
    for (u32 i=0;i<FILE_BYTES;i+=512) {
        u32 n=4096;
        if (n>FILE_BYTES-i) n=FILE_BYTES-i;
        assert(locate(i,&n)==DATA+1+i/512);
    }
    u32 n=512;
    assert(!locate(1,&n) && !locate(FILE_BYTES,&n) && !locate(0xfffffe00,&n));
    n=7; assert(!locate(0,&n)); n=8192; assert(!locate(0,&n));
    /* Move just one cluster beyond the file, then rejoin it. */
    format();
    link_cluster(6,30000); link_cluster(30000,8);
    assert(scan() && extents_used==3);
    n=4096; assert(locate(0,&n)==DATA+1 && n==2048);
    n=4096; assert(locate(2048,&n)==DATA+29998 && n==512);
    n=4096; assert(locate(2560,&n)==DATA+6 && n==4096);
    format();
    capacity--; reject(30);
    mbr[440]++; reject(30);
    mbr[462]++; reject(30);
    bpb[16]=1; reject(31);
    bpb[13]=3; reject(31);
    store32(bpb+36,2); reject(31);
    bpb[71]='X'; reject(31);
    link_cluster(1,0x7ffffff); reject(31);
    corrupt=START+RESERVED+FAT+100; reject(32);
    link_cluster(2,2); reject(33);
    memcpy(root_entry+32,root_entry,32); reject(34);
    root_entry[11]=16; reject(34);
    root_entry[28]++; reject(34);
    link_cluster(10,8); reject(35);
    link_cluster(7,0xfffffff); reject(35);
    link_cluster(FILE_BLOCKS+2,30000); reject(35);
    link_cluster(2,30000); link_cluster(30000,0xfffffff);
    link_cluster(5,30000); reject(35); /* overlap after directory terminator */
    for (u32 i=0;i<=MAX_EXTENTS;i++) link_cluster(3+i*2,5+i*2);
    reject(36);
    marker=DATA+1; reject(38);
    marker=DATA+FILE_BLOCKS; reject(38);
    return 0;
}
