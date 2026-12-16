# Leave the firmware stack before resetting the USB host.
.text
.globl gate_main
gate_main:
    leaq ble_stack+32768-32(%rip), %rsp
    call bootstrap
    ud2
