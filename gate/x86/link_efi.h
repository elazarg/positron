/* Only the operator-link image loads Wi-Fi files and checks UEFI Wi-Fi protocols. */
static u32 read_radio(struct file *root, const u16 *path, int pnvm) {
    static u8 ucode[1752652+1], board[55096+1];
    struct file *file = 0;
    if (root->open(root, &file, path, 1, 0) || !file) return 0;
    u8 *buffer = pnvm ? board : ucode;
    u64 capacity = pnvm ? sizeof(board) : sizeof(ucode), size = capacity;
    u64 error = file->read(file, &size, buffer);
    file->close(file);
    return !error && size < capacity && radio_parse(buffer, (u32)size, pnvm) ? 2 : 1;
}

static void wifi_protocols(struct boot_services *bs) {
    void *protocol;
    /* Check only for installed interfaces. Do not scan, associate, retain
     * the interfaces after handoff or assume they cover the onboard NIC. */
    static const struct guid wifi[] = {
        {0x0da55bc9, 0x45f8, 0x4bb4, {0x87,0x19,0x52,0x24,0xf1,0x8a,0x4d,0x45}},
        {0x1b0fb9bf, 0x699d, 0x4fdd, {0xa7,0xc3,0x25,0x46,0x68,0x1b,0xf6,0x3b}}
    };
    for (unsigned i = 0; i < 2; ++i) {
        protocol = 0;
        if (!bs->locate_protocol(&wifi[i], 0, &protocol) && protocol)
            boot.wifi = i+1;
    }
}
