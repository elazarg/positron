# Keep the firmware at its measured location. Overlap fails assembly.
.section .bundle,"dr"
.globl workspace, layout, with_pad, thinkpad, firmware, catalog
workspace: .incbin "workspace"
layout:    .incbin "layout"
with_pad:  .incbin "with_pad"
thinkpad:  .incbin "thinkpad"
.org 0x98fc,0
firmware:  .incbin "firmware"
catalog:   .incbin "catalog"
