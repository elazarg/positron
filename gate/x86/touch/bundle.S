# Read-only boot inputs. The receiver verifies each executable before use.
.section .bundle,"dr"
.globl driver, workspace, layout, with_pad
driver:    .incbin "driver"
workspace: .incbin "workspace"
layout:    .incbin "layout"
with_pad:  .incbin "with_pad"
.globl thinkpad, firmware, catalog
thinkpad:  .incbin "thinkpad"
firmware:  .incbin "firmware"
catalog:   .incbin "catalog"
