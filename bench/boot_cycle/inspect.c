/* The V13.2 compatibility probe only reads the partition records. */
#include "usb.h"

static u32 info_words[20];
int positron(struct service *api,u32 op,u32 page,u8 *dst,u32 n) {
    if (op==START) {
        if (page!=0x53564331 || !host(api)) return -1;
        if (attach(api->config(0)==0xa36d8086 ? 17 : 1,api->clock) && ready(api) && read_one(0)) {
            info_words[5]=word(SECTOR+510)==0xaa55;
            info_words[6]=!!number(SECTOR+440);
            info_words[7]=SECTOR[450];
            info_words[8]=number(SECTOR+454);
            info_words[9]=number(SECTOR+458);
            info_words[10]=empty(SECTOR+462,48);
            if (info_words[8]==2048 && read_one(2048)) {
                info_words[11]=word(SECTOR+11);
                info_words[12]=SECTOR[13];
                info_words[13]=SECTOR[16];
                info_words[14]=number(SECTOR+28);
                info_words[15]=number(SECTOR+32);
                info_words[16]=number(SECTOR+44);
                info_words[17]=same(SECTOR+71,(const u8 *)"POSITRON   ",11);
                info_words[18]=word(SECTOR+40);
                info_words[19]=same(SECTOR+82,(const u8 *)"FAT32   ",8);
            }
        }
        release();
        info_words[0]=error;
        info_words[1]=port;
        info_words[2]=drive_phase;
        info_words[3]=capacity;
        info_words[4]=BUSY;
        return page;
    }
    if (op==TICK || op==PAUSE) return 0;
    if (op!=REPORT) return -1;
    if (page==14 && n>=4) { store32(dst,POS_VERSION); return 4; }
    if (page!=24 || n<sizeof(info_words)) return -1;
    copy(dst,(u8 *)info_words,sizeof(info_words));
    return sizeof(info_words);
}
