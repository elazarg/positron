// Only for acpiexec's simulated region. Never loaded into the guest.
DefinitionBlock ("", "SSDT", 2, "POSITR", "STIMULUS", 1)
{
    External (\_SB.PECR, OpRegionObj)
    Field (\_SB.PECR, ByteAcc, NoLock, Preserve) {
        DW00, 32, DW01, 32, DW02, 32, DW03, 32, DW04, 32
    }
    Method (PSET, 5) {
        DW00 = Arg0
        DW01 = Arg1
        DW02 = Arg2
        DW03 = Arg3
        DW04 = Arg4
    }
}
