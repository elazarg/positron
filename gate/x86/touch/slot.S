# Keep the following USB driver and its callable services at the measured
# addresses. Assembly fails if the session grows beyond its original slot.
.include "session.s"
.text
.org 0x1b30,0xcc
# Reserve the space freed by the smaller session read-only data. Keep
# the original slot before the USB strings, checked by layout_symbols().
.section .rdata,"dr"
.zero 64
