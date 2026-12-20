# The only code in the test receiver is three host call stubs. The
# writable state starts on a different page. No executable heap.
.section .receiver,"ax"
.globl station
station:
.org 0xdcc0
jmp wait_mock
.org 0xf340
jmp command_mock
.org 0xfcd0
jmp descriptor_mock

.section .station_state,"aw",@nobits
.space 0x6f0000

.text
.globl wired
wired:
.incbin "mouse.bin",4
.section .note.GNU-stack,"",@progbits
