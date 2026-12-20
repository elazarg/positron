/* Map cards show availability. Counters and recovery instructions stay
 * behind the matching selection. The controller owns the other fields. */
static u32 input_view;
static int mouse_host(void) { return link->pci[0][0]==0xa36d8086; }
/* Discovery publishes the candidate mask in word 4. Phase 1 persists
 * with a nonzero mask only when several low-speed devices qualify. */
static int ambiguous(void) { return device[0]==1 && device[4]; }
static int retryable(void) {
    return mouse_host() && !ambiguous() && device[0]!=2 && device[0]!=13;
}
static const char *mouse_status(void) {
    static const char message[][21]={
        "STOPPED", "WAITING FOR MOUSE", "READY", "USB BUSY",
        "PORT RESET FAILED", "USB SLOT ERROR", "ADDRESS FAILED",
        "CHECK MOUSE MODEL", "UNSUPPORTED MOUSE", "SETUP FAILED",
        "BOOT MODE FAILED", "DISCONNECTED", "INPUT ERROR", "RESTART REQUIRED"
    };
    if (ambiguous()) return "MULTIPLE DEVICES";
    return mouse_host() && device[0]<14 ? message[device[0]] : "NOT AVAILABLE";
}
static const char *pad_status(void) {
    if (!pad[0]) return pad[1] ? "INPUT ERROR" : "NOT AVAILABLE";
    return requested_mode==3 && !mode_error ? "PRECISION MODE" : "MOUSE MODE";
}
static void input_cards(void) {
    u32 phase=device[0];
    target=map_pixels;
    cells(40,218,1,phase==2 ? GREEN : SUB,"WIRED MOUSE",18);
    u32 tone=phase==2 ? GREEN : ambiguous() || (phase>2 && phase!=11) ? AMBER : SUB;
    cells(29,230,1,tone,mouse_status(),20);
    cells(29,240,1,SUB,retryable() || ambiguous() ? "3 FOR HELP" : "",20);
    cells(493,281,1,pad[0] ? GREEN : pad[1] ? AMBER : SUB,pad_status(),20);
    cells(493,291,1,SUB,"",20);
    target=0;
}
static void input_detail(u32 id) {
    int usb=id==3;
    int active=usb ? device[0]==2 : pad[0]!=0;
    cells(454,423,1,active ? GREEN : AMBER,usb ? mouse_status() : pad_status(),24);
    if (active) {
        label(454,436,SUB,usb ? "LOGITECH  /  PORT" : "SYNAPTICS  /  I2C 1");
        if (usb) number_at(562,436,1,2,WHITE,device[1]);
        label(454,447,SUB,usb ? "REPORTS" : "POLLS / S");
        number_at(528,447,1,10,WHITE,usb ? device[3] : perf.polls_s);
        label(454,458,SUB,usb ? "CLICKS" : "TAPS");
        number_at(528,458,1,10,WHITE,usb ? usb_presses : taps);
    } else if (usb && ambiguous()) {
        label(454,441,SUB,"LEAVE ONE LOW-SPEED");
        label(454,458,SUB,"USB DEVICE CONNECTED");
    } else if (usb && retryable()) {
        label(454,441,SUB,"PLUG LOGITECH DIRECTLY");
        label(454,458,BLUE,"M  RETRY CONNECTION");
    } else label(454,441,SUB,"USE THE KEYBOARD");
}
