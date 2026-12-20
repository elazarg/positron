/* The dashboard owns the shared pointer. The wired extension owns slot 2
 * only while waiting, active, or unable to confirm a release. */
extern u32 wired(u64,u32,u32 *);
static u64 base_address, next_input, retry_at;
static u32 retries_left;
static void release_mouse(void) {
    if (focus.owner==2) cancel();
    usb_buttons=0;
    if (pointer_source==2) {
        cursor(1);
        pointer_source=0;
    } else cursor(0);
}
static void stop_input(void) {
    retry_at=0;
    if (device[0]==1 || device[0]==2) wired(base_address,0,device);
    release_mouse();
}
static void mouse_state(void) {
    retry_at=0;
    previous_reports=device[3];
    if (device[0]==2) retries_left=1;
    else {
        release_mouse();
        /* Detach resumes discovery. Give reset and transfer failures
         * one delayed retry. Never loop on a bad device or a busy slot. */
        if (device[0]==11 || ((device[0]==4 || device[0]==12) && retries_left)) {
            retry_at=ticks()+500ull*perf.tsc_khz;
            retries_left=0;
        }
    }
}
static void start_mouse(void) {
    if (device[0]==2 || device[0]==13) return;
    retries_left=1;
    if (device[0]!=1) wired(base_address,1,device);
    mouse_state();
}
static void input_tick(u64 now,u64 clock) {
    if (retry_at && now>=retry_at) {
        wired(base_address,1,device);
        mouse_state();
    }
    u32 old=device[0];
    if ((old!=1 && old!=2) || now-next_input<clock*3) return;
    next_input=now;
    u32 data=wired(base_address,2,device);
    if (old!=device[0]) mouse_state();
    if (device[0]!=2 || !(data>>31)) return;
    /* A quiet report does not take a pending click away from the pad. */
    if (!(data&0xffff00) && (data&7)==usb_buttons) return;
    contact.candidate=0;
    if (!usb_buttons && (data&7)) usb_presses++;
    move(2,(signed char)(data>>8),(signed char)(data>>16),data&7,0);
}
static void sync_inputs(void) {
    u32 current=device[0] | pad[0]<<8 | !!pad[1]<<16 | requested_mode<<17 |
                !!mode_error<<24 | ambiguous()<<25 | device[1]<<26;
    if (input_view==current) return;
    input_view=current;
    input_cards();
    if (!perf.page) present(selected_map());
    if (focus.pin==3 || focus.pin==8) trace_panel(1);
}
