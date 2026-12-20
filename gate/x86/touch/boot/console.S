# The status strip no longer draws packet sequence numbers. Keep plot
# and the following SHA-256 unit at their published service addresses.
.include "console-prefix.s"
.org 0x3ff0,0xcc
.include "console-rest.s"
.text
.org 0x5f70,0xcc
