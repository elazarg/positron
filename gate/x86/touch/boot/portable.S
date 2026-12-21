# A separate application loaded by UEFI. Keep it beyond all measured
# services and the USB boot ticket. No relocations between the programs.
.section .uefi,"dr"
.globl portable_image, portable_end
portable_image: .incbin "portable"
portable_end:
