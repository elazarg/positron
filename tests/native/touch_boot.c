#include "startup.c"

static void run(void) {
    launched=ready=finished=mouse=attached=frame=wake=reset=0;
    live.generation=live.enabled=1;
    desktop_step();
    assert(!live.staged && !live.trial);
}
int main(void) {
    info.bus[0]=0xa3688086;
    info.bus[1]=0xa3698086;
    run();
    assert(live.generation==13 && !wake && !frame && finished);
    memcpy(info.names[5],"SYNA7DB5",8);
    wrong_product=1;
    run();
    assert(!wake && !reset && !mouse && !attached && !frame && finished);
    wrong_product=0;
    wake_error=1;
    run();
    assert(wake && !reset && !attached && !mouse && finished);
    wake_error=0;
    run();
    assert(wake && reset && attached && mouse && frame && finished && live.generation==13);
    desktop_step();
    assert(mouse==1 && finished==1);
    rejected_frame=1;
    run();
    assert(!mouse && !finished && live.generation!=13);
    return 0;
}
