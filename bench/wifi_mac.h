static void (*hash256)(const u8 *,u32,u8 *);

/* HMAC-SHA256 with a 32-byte key. Callers have fixed inputs up to 128 bytes. */
static void mac256(u8 *out,const u8 *key,const u8 *data,u32 n) {
    u8 buffer[64+128];
    for (u32 i=0;i<64;i++) buffer[i]=0x36^(i<32 ? key[i] : 0);
    copy(buffer+64,data,n);
    hash256(buffer,64+n,buffer+64);
    for (u32 i=0;i<64;i++) buffer[i]^=0x36^0x5c;
    hash256(buffer,96,out);
    erase(buffer,sizeof(buffer));
}
