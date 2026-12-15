; BIOS marker in the unused track before the DOS partition. One CPU, no TSR.
bits 16
org 100h
    mov ah,0dh                    ; write DOS buffers
    int 21h
    push cs
    pop es
    mov bx,sector
    mov ax,0301h
    mov cx,2
    mov dx,80h
    int 13h
    jc error
    mov ax,0201h                  ; force a seek past any buffered write
    mov cx,32
    mov dx,80h
    int 13h
    mov dx,notice
    mov ah,09h
    int 21h
    sti
.wait:
    hlt
    jmp .wait
error:
    mov ax,4c01h
    int 21h
%ifdef RELOAD
notice db 'Loading games and restarting MS-DOS...$'
sector db 'POSITRON:LOAD',0
%else
notice db 'Shutting down...$'
sector db 'POSITRON:OFF',0
%endif
    times 512-($-sector) db 0
