bits 16
org 600h
 xor ax, ax
 mov ds,ax
 mov es,ax
 cli
 mov ss,ax
 mov sp,7c00h
 sti
 cld
 mov si,7c00h
 mov di,600h
 mov cx,256
 rep movsw
 jmp 0:go
go:
 mov bx,7c00h
 mov ax,201h
 mov cx,1
 mov dx,180h
 int 13h
 jc error
 mov si,600h+446
 jmp 0:7c00h
error:
 int 18h
