// Synthetic namespace for two independent readers. No control methods write.
DefinitionBlock ("", "SSDT", 2, "POSITR", "PWRSENSE", 1)
{
    Scope (\_SB) {
        OperationRegion (PECR, EmbeddedControl, 0x20, 20)
        Field (PECR, ByteAcc, NoLock, Preserve) {
            ADAP, 8,
            BSTA, 8,
            FLAG, 8,
            UNIT, 8,
            RATE, 32,
#ifdef EXTENDED
            FULL, 32,
            RMNG, 32,
#else
            RMNG, 32,
            FULL, 32,
#endif
            VOLT, 32
        }
        Device (ACAD) {
            Name (_HID, "ACPI0003")
            Name (_STA, 15)
#ifdef INDIRECT
            Method (_PSR, 0) { Return (And (ADAP, 1)) }
#else
            Method (_PSR, 0) { Return (ADAP) }
#endif
        }
        Device (BAT0) {
            Name (_HID, EisaId ("PNP0C0A"))
            Method (_STA, 0) { Return (BSTA) }
#ifdef EXTENDED
            Method (_BIX, 0) {
                Return (Package () {
                    1, UNIT, 45000, FULL, 1, 14200, 1000, 900,
                    9, 99000, 2000, 1000, 2000, 1000, 1, 1,
                    "LAB", "0", "LION", "POSITRON", 0
                })
            }
#else
            Method (_BIF, 0) {
                Return (Package () {
                    UNIT, 45000, FULL, 1, 14200, 1000, 900, 1, 1,
                    "LAB", "0", "LION", "POSITRON"
                })
            }
#endif
            Method (_BST, 0) { Return (Package () { FLAG, RATE, RMNG, VOLT }) }
        }
    }
}
