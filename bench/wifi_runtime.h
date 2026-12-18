/* Fixed SEC_RT records of the same verified 46.7e3e4b69 image.
 * Stop at the paging separator. CSS and paged data are for a later
 * command, after ALIVE. The CPU separator follows the fourth record. */
static const u32 section[8][3]={
    {768,0x00404000,696}, {1476,0x00800000,98304}, {99792,0,229376},
    {329180,0x00456000,230624}, {960040,0x00405000,696},
    {960748,0xc0080000,65536}, {1026296,0xc0880000,32768}, {1059076,0x80448000,56208}};

static u32 runtime_status(u32 index) {
    u32 mask=(2u<<(index%4))-1;
    return index<4 ? mask : 0xffff|(mask<<16);
}
