/* Offline ACPICA overlay for this ThinkPad DSDT only. Simulated fields. */
DefinitionBlock ("", "SSDT", 2, "POS", "PADLAB", 1)
{
    External (\TDVI, FieldUnitObj)
    External (\TDPI, FieldUnitObj)
    External (\TPDM, FieldUnitObj)
    External (\OSYS, FieldUnitObj)
    External (\_SB.PC00.I2C0.TPD0.INT1, BuffFieldObj)
    External (\_SB.PC00.I2C0.TPD0.UHMS, MethodObj)
    External (\_SB.PC00.I2C0.TPD0._DSM, MethodObj, IntObj, {BuffObj, IntObj, IntObj, PkgObj})
    Method (PTST, 3, Serialized)
    {
        \TDVI = Arg0
        \TDPI = Arg1
        \OSYS = 0x07df
        \TPDM = Zero
        \_SB.PC00.I2C0.TPD0.INT1 = Arg2
        Return (\_SB.PC00.I2C0.TPD0.UHMS ())
    }
    Method (PREG, 0, Serialized)
    {
        Return (\_SB.PC00.I2C0.TPD0._DSM (ToUUID ("3CDFF6F7-4267-4555-AD05-B30A3D8938DE"), One, One, Package () {}))
    }
}
