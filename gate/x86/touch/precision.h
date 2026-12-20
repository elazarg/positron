/* Synaptics 06CB:CD41. HID feature 4 selects compatibility mouse (0)
 * or precision touchpad (3). The report length includes the two-byte
 * length and the report ID. STOP belongs on the last byte only. */
static u32 pad_mode(u32 mode) {
    if ((mode!=0 && mode!=3) || word(hid+16)!=0x22 || word(hid+18)!=0x23) return 5;
    u32 cmd[]={0x2c,0x22,0,0x34,3,0x23,0,4,0,4,0x200|mode};
    u8 scratch[1];
    return dw_transfer(bar,cmd,10,scratch);
}

/* ID + 1 tracks a single finger, 0 is clear and 255 suppresses taps
 * after palm input or multiple fingers until everyone has lifted. */
static struct {
    u64 start, moved;
    int x, y, sx, sy, rx, ry;
    u32 finger, button, candidate, fine;
} contact;

static void reset_contact(void) {
    contact.finger=contact.button=contact.candidate=0;
}

/* Report 3 has five contact slots and a separate integrated switch.
 * Contact count includes lifts, and the button can operate on its own.
 * Anchor movement in the pad's coordinates. Re-reading a stale report
 * therefore produces no motion, even when the other pointer has moved. */
static void precise(const u8 *input,u64 now,u64 clock) {
    u32 n=input[30], button=input[31]&1;
    int dx=0,dy=0,tap=0;
    if (button || contact.button) contact.candidate=0;
    if (n>1) {
        contact.candidate=0;
        contact.finger=n>5 ? 255 : 0;
        for (u32 i=0; i<n && i<5; i++)
            if (input[3+i*5]&2) contact.finger=255;
    } else if (!n || !(input[3]&2)) {
        u32 id=1+((input[3]>>2)&7);
        tap=contact.candidate && (!n || id==contact.finger) && now-contact.start<=180*clock;
        contact.finger=contact.candidate=0;
    } else {
        u32 id=1+((input[3]>>2)&7);
        int x=word(input+4), y=word(input+6);
        if (!(input[3]&1) || id>6 || x>1236 || y>896) {
            contact.finger=255;
            contact.candidate=0;
        } else if (id!=contact.finger) {
            contact.candidate=!contact.finger && !button && !contact.button;
            contact.finger=id;
            contact.start=contact.moved=now;
            contact.fine=1;
            contact.x=x;
            contact.y=y;
            contact.sx=contact.sy=contact.rx=contact.ry=0;
        } else {
            x-=contact.x;
            y-=contact.y;
            /* Keep the original tap radius in sensor space. At 12
             * counts/mm a 54 mm brisk sweep can cross the whole screen.
             * Use the same gain on both axes. Carry eighths of a pixel. */
            if (x*x+y*y>16*16) contact.candidate=contact.fine=0;
            int vx=x-contact.sx,vy=y-contact.sy;
            if (vx || vy) {
                u64 ms=(now-contact.moved)/clock;
                int elapsed=ms<6 ? 6 : ms>32 ? 32 : ms;
                int speed=8*(__builtin_abs(vx)>__builtin_abs(vy) ? __builtin_abs(vx) : __builtin_abs(vy))/elapsed;
                int gain=contact.fine && now-contact.start<=180*clock ? 2 : speed<4 ? 4 : speed>12 ? 12 : speed;
                contact.rx+=vx*gain;
                contact.ry+=vy*gain;
                dx=contact.rx/8;
                dy=contact.ry/8;
                contact.rx%=8;
                contact.ry%=8;
                contact.sx=x;
                contact.sy=y;
                contact.moved=now;
            }
        }
    }
    if (dx || dy || tap || button!=contact.button) pad_move(dx,dy,button,tap);
    contact.button=button;
}
