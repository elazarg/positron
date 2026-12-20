/* Read the ACPI reset description from the measured loader's final EFI map.
 * Require one complete, checksummed FADT in ACPI reclaim memory. As in the
 * inventory trial, no address from a candidate table is dereferenced. */
struct reset_info { u32 tables, flags, space, width, offset, access, port, value; };
static void fadt(const struct boot_info *boot,struct reset_info *out) {
    if (boot->map_step<40 || boot->map_step%8 || !boot->descriptors ||
        (u64)boot->map_step*boot->descriptors>256*1024) return;
    u32 budget=8u<<20;
    for (u32 i=0;i<boot->descriptors;i++) {
        const u64 *d=(const void *)(boot->image_base+0x12130+i*boot->map_step);
        if ((u32)d[0]!=9) continue;
        if (!d[1] || d[1]%4096 || !d[3] || d[3]>budget/4096 ||
            d[1]>(1ull<<47)-d[3]*4096) { out->tables=~0u; return; }
        u32 n=d[3]*4096;
        budget-=n;
        const u8 *start=(const u8 *)d[1];
        for (u32 at=0;at+129<=n;at++) {
            const u8 *p=start+at;
            if (number(p)!=0x50434146) continue;
            u32 length=number(p+4);
            if (length<129 || length>4096 || length>n-at || p[8]<2) continue;
            u8 sum=0;
            for (u32 k=0;k<length;k++) sum+=p[k];
            if (sum) continue;
            out->tables++;
            out->flags=(number(p+112)>>10)&1;
            out->space=p[116];
            out->width=p[117];
            out->offset=p[118];
            out->access=p[119];
            out->port=number(p+124) || number(p+120)>65535 ? 0 : number(p+120);
            out->value=p[128];
        }
    }
}
