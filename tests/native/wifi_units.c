#include "../../bench/wifi_units.c"
#include <assert.h>
#include <stdlib.h>
#include <string.h>

static u8 table[512];
static u32 size;

/* Part of the Predator's recorded layout: two bridges and two units. */
static void reset(void) {
    static const struct function seen[]={
        {.bdf=0x000},{.bdf=0x008,.secondary=1,.last=1},{.bdf=0x010},{.bdf=0x0a0},
        {.bdf=0x0a3},{.bdf=0x0e8,.secondary=6,.last=6},{.bdf=0x100},{.bdf=0x102},
        {.bdf=0x600}};
    memset(&summary,0,sizeof(summary));
    memset(units,0,sizeof(units));
    memset(regions,0,sizeof(regions));
    memset(devices,0,sizeof(devices));
    memset(table,0,sizeof(table));
    summary.count=sizeof(seen)/sizeof(*seen);
    for (u32 i=0; i<summary.count; i++) {
        devices[i]=seen[i];
        devices[i].unit=NONE;
    }
    size=48;
}
static u8 *entry(u32 type,u32 flags,u64 first,u64 last) {
    u8 *e=table+size;
    e[0]=type;
    e[2]=type ? 24 : 16;
    e[4]=type ? 0 : flags;
    memcpy(e+8,&first,8);
    if (type) memcpy(e+16,&last,8);
    size+=e[2];
    return e;
}
static void scope(u8 *e,u32 type,u32 bus,const char *path) {
    u8 *s=table+size;
    u32 n=strlen(path);
    s[0]=type;
    s[1]=6+n;
    s[5]=bus;
    for (u32 i=0; i<n; i++) s[6+i]=path[i]-'a';
    size+=s[1];
    e[2]+=s[1];
    assert(size<=sizeof(table));
}
static u32 unit(u32 bdf) { return devices[find(bdf)].unit; }
static u32 held(u32 bdf) { return devices[find(bdf)].regions; }

/* Letters are slot and function numbers from 'a' for zero. */
static void predator(u32 flags) {
    reset();
    u8 *e=entry(0,0,0x1000,0);
    scope(e,1,0,"ca");
    e=entry(0,flags,0x2000,0);
    scope(e,3,0,"\x7f""a");
    scope(e,4,0,"\x7f""a");
    e=entry(1,0,0x70000000,0x7000ffff);
    scope(e,1,0,"ua");
    e=entry(1,0,0x80000000,0x807fffff);
    scope(e,1,0,"ca");
}

int main(void) {
    predator(1);
    assert(!place(table,size));
    assert(summary.units==2 && summary.regions==2 && summary.other==2);
    assert(!summary.unplaced && !summary.conflicts && !summary.unknown && !summary.unresolved);
    for (u32 i=0; i<summary.count; i++)
        assert(devices[i].unit==(devices[i].bdf==0x010 ? 1 : 2));
    assert(held(0x0a0)==1 && held(0x010)==2 && !held(0x0a3) && !held(0x100));
    assert(regions[0].pages==16 && regions[1].pages==2048);
    assert(units[1].all && units[1].other==2 && units[0].scopes==1 && !units[0].sampled);

    /* Without a unit for the remainder, eight functions have no place. */
    predator(0);
    assert(!place(table,size) && summary.unplaced==8 && unit(0x010)==1);

    /* Every shorter table is rejected or parsed within its own bytes. */
    predator(1);
    u8 whole[sizeof(table)];
    u32 full=size;
    memcpy(whole,table,sizeof(table));
    for (u32 n=0; n<full; n++) {
        u8 *exact=malloc(n ? n : 1);
        memcpy(exact,whole,n);
        reset();
        assert(place(exact,n)<0 || n==48 || n==72 || n==104 || n==136);
        free(exact);
    }

    /* A bridge scope takes the bridge and its bus. A path picks one function. */
    reset();
    scope(entry(0,0,0x1000,0),2,0,"ba");
    scope(entry(0,0,0x2000,0),1,0,"\x7e""aaa");
    assert(!place(table,size));
    assert(unit(0x008)==1 && unit(0x100)==1 && unit(0x102)==1 && unit(0x600)==2);
    assert(unit(0x0e8)==NONE && summary.unplaced==5);
    reset();
    scope(entry(0,1,0x1000,0),1,0,"bbac");
    assert(!place(table,size) && summary.unresolved==1);
    reset();
    scope(entry(0,0,0x1000,0),1,0,"baac");
    assert(!place(table,size) && unit(0x102)==1 && unit(0x100)==NONE);

    /* Two units naming one function, and a function that is absent. */
    reset();
    scope(entry(0,0,0x1000,0),1,0,"ua");
    scope(entry(0,1,0x2000,0),1,0,"ua");
    assert(!place(table,size) && unit(0x0a0)==MANY && summary.conflicts==1);
    reset();
    u8 *e=entry(0,1,0x1000,0);
    scope(e,1,0,"\x7f""g");
    scope(e,1,0,"");
    scope(e,7,0,"aa");
    assert(!place(table,size) && summary.unresolved==2 && summary.unknown==1);

    /* Structural errors. */
    reset();
    entry(0,1,0x1000,0);
    entry(0,1,0x2000,0);
    assert(place(table,size)<0);
    reset();
    entry(1,0,0x2000,0x1fff);
    assert(place(table,size)<0);
    reset();
    entry(1,0,0x2000,0x2ffe);
    assert(place(table,size)<0);
    reset();
    e=entry(0,1,0x1000,0);
    scope(e,1,0,"a");
    assert(place(table,size)<0);
    reset();
    e=entry(0,1,0x1000,0);
    scope(e,1,0,"aa");
    e[17]=4;
    assert(place(table,size)<0);

    /* Another segment is ignored. Extra units are reported, not dropped silently. */
    reset();
    e=entry(0,1,0x1000,0);
    e[6]=1;
    assert(!place(table,size) && !summary.units && summary.unplaced==9);
    reset();
    for (u32 i=0; i<5; i++) entry(0,0,0x1000,0);
    assert(!place(table,size) && summary.units==4 && summary.clipped==4);
    return 0;
}
