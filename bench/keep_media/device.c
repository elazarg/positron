/* One USB mass storage interface, with no fallback to Block I/O. */
#include "device.h"
#include "transport.h"

static int inspecting, ended;

static void bind_device(void *image) {
    claim(image);
    if (claimed && !live) stop(&driver, selected, 0, 0);
}

int transport_ready(void) { return live && !inspecting; }
int probe_available(void) { return services && driver.handle && !ended; }

/* A timeout alone does not release the interface. Wait for the firmware
 * to stop the old driver. F5 may then inspect the original port again. */
int begin_probe(void) {
    if (!probe_available() || live || claimed || inspecting || !candidate(services)) return 0;
    inspecting = 1;
    bind_device(0);
    inspecting = live;
    return inspecting;
}

int end_probe(int accept) {
    if (!inspecting) return 0;
    if (live && !accept) stop(&driver, selected, 0, 0);
    inspecting = 0;
    return accept && live;
}

static int identified(void) {
    if (!command(0x28, 0, witness, SECTOR)) return 0;
    if (identity()) return 1;
    /* A new volume on this attachment has no grant. Drop the binding. */
    if (claimed) stop(&driver, selected, 0, 0);
    return 0;
}

/* No background requests. The last command must finish before release.
 * A failed close leaves the binding stopped and blocks the firmware call. */
int finish_usb(void) {
    if (!transport_ready() || !identified() || !command(0x35, 0, 0, 0)) return 0;
    ended = 1;
    return !stop(&driver, selected, 0, 0);
}

int read_slot(unsigned sector, void *data) {
    return region(sector) && identified() && command(0x28, sector, data, SECTOR * SECTORS);
}

int write_slot(unsigned sector, const void *data) {
    /* Check the header again before writing the tail with its digest. */
    const unsigned prefix = SECTOR * (SECTORS - 1);
    return transport_ready() && region(sector) && identified() && command(0x35, 0, 0, 0) &&
           command(0x2a, sector, (void *)data, prefix) && command(0x35, 0, 0, 0) &&
           identified() && command(0x2a, sector + SECTORS - 1, (u8 *)data + prefix, SECTOR) &&
           command(0x35, 0, 0, 0);
}
