/* Shared register sequence in the two queue-zero trials. */
    /* Clear the 31-queue scheduler's SRAM context, status and translation
     * area. The byte-count table for queue zero starts 1 KiB after CMD. */
    csr[0x410/4]=0x817080+0x600;
    for (u32 i=0x600;i<0x81c;i+=4) csr[0x418/4]=0;
    poke(0xa02c08,(bus(CMD)+1024)>>10);
    poke(0xa02e54,0);
    poke(0xa02d0c,1u<<19);
    poke(0xa02e48,prph(0xa02e48)&~1u);
    csr[0x460/4]=0;
    poke(0xa02c68,0);
    csr[0x410/4]=0x817080+0x600;
    csr[0x418/4]=0;
    csr[0x418/4]=0x00400040;
    poke(0xa02d0c,0x017f001f);
    poke(0xa02e54,1);
    poke(0xa02c10,1u<<7);
    csr[0x1de0/4]=0x80000008;
    csr[0x1e98/4]|=2;
