# tests/data — committed fixtures

Golden inputs, so the unit tests run without QEMU, a toolchain, or a network.
Every file here needs one line saying where it came from and how to remake it.

- `elffix.elf` (6080 B) — a real linked RISC-V64 ELF built from the `no_std`
  crate in `elffix/` (kept beside it so the fixture is reproducible, not
  magic): `cd tests/data/elffix && CARGO_TARGET_DIR=$REPO/build/cargo cargo
  build --release && rust-objcopy --remove-section=.debug_frame
  --remove-section=.debug_line --remove-section=.debug_str
  $REPO/build/cargo/riscv64imac-unknown-none-elf/release/elffix
  ../elffix.elf`. Two `PT_LOAD` segments — `r-x` at `0x8000_0000` and `rw-` at
  `0x8000_0108` whose `memsz` exceeds its `filesz` by 512 bytes — which is what
  makes it a `.bss` test rather than a hex dump. Booted with `-bios none` it
  prints `elf fixture data=ok bss=ok`: it volatile-reads its `.data` word and
  its whole `.bss` array, so a loader that skipped either says `BAD` instead.
  Used by `tests/test_elf.py`.
