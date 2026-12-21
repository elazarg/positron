/* Only the wrapper handles Bluetooth. No PCI access, controller ownership,
 * processor traps, firmware exit or driver dispatch from the other end. */
#ifndef POSITRON_INPUT_RADIO_H
#define POSITRON_INPUT_RADIO_H
#include "../input_lab/monitor.h"
#include "../../gate/x86/ble/seed.h"

extern struct services *services;
extern struct companion observer;
/* Optional signed-trial profile. Ordinary observers have no such service. */
struct development_api {
    int (*prepare)(struct loaded *);
    int (*request)(const u8 *, u32, u8 *);
};
extern const struct development_api *development;
void usb_install(void *);
int usb_uninstall(void);
int present(void);
const char *attach(int);
int release(void);
void send_control(const u8 *, u32);
void send_bulk(const u8 *, u32);
unsigned receive_bulk(u8 *, int);
unsigned receive_interrupt(u8 *);
void start_radio(void);
void stop_radio(void);
void service_radio(void);
void authenticated(u32);
void begin_link(void);
void end_link(void);
void att_reset(void);
u32 att(const u8 *, u32, u8 *);
extern const u8 advert[32];
extern u8 root_key[17];
extern pull_fn fetch_frame;
extern u8 *pending;
void intel_start(void);
void firmware(void);
#endif
