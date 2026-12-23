/* Separate device model and firmware results. The pad driver sees only
 * the resolved route. The bus script checks its first register read. */
#include "route_vm.c"
#include "../../gate/x86/i2c_pad/resources.h"
#include "resources_data.h"

u64 acpi_main(void *image, struct system *s) {
    struct pad_wiring simulated = {"\\_SB.PC00.I2C0", "\\_SB.GPI0", 400000, 0x55};
    struct pad_assignment assignment;
    if (!pad_resources(&assignment, &simulated, compatible, resources, sizeof(resources),
                       descriptor_result)) return UNSUPPORTED;
    addresses[0] = model_address == 0x15 ? 0x2c : 0x15;
    addresses[1] = model_address;
    platform.address = assignment.address;
    platform.descriptor = assignment.descriptor;
    return fixture_main(image, s);
}
