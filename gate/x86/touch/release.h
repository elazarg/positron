/* EfiLoaderCode for two 32 KiB release slots. The public modulus is
 * pinned for this boot. The signing key is never on the target. */
u64 live_pages;
u8 modulus[257];
static void release_memory(struct boot_services *bs, struct file *root) {
    if (read_local(root,u"\\EFI\\POSITRON\\UPDATE.PUB",modulus,sizeof(modulus))!=256) return;
    if (!(modulus[0]&128) || !(modulus[255]&1) || !bs->allocate_pages) return;
    if (bs->allocate_pages(0,1,16,&live_pages)) live_pages=0;
}
