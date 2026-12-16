# Continue the ThinkPad USB experiment

The Windows computer runs Codex and stays online. The ThinkPad runs the
experimental x86-64 POSITRON image directly from USB. The aim is to keep
an external controller available while Linux is down, observe the physical
machine, and adapt to what it actually does.

## Where we left off

* The USB image and radio files passed readback. The same image passed
  keyboard and recovery checks in QEMU. A Windows operator also exercised
  reconnect and replay handling against a hosted VM. See the
  [measurements](../../../bench/results/X86-LINK.md).
* The [first physical run](../../../bench/results/X86-LINK.md#thinkpad-usb-run) reached PARKED. The native image can inspect the
  Intel device and parse firmware inputs. It cannot join Wi-Fi. The
  ThinkPad's Linux relay, SSH and Tailscale stop at reboot.
* The only live feedback for this boot is the screen as reported by the
  person at the ThinkPad. The only command path is its built-in keyboard.
  A prediction or a VM result never counts as an observation.

The [second physical run](../../../bench/results/X86-LIVE.md#thinkpad-function-replacement) completed Load, Run, recovery, replacement and Park.

## Repeating the physical experiment

1. Run `hostname` and `git rev-parse --short HEAD` in this project.
   Confirm Codex is executing on the Windows operator before the ThinkPad
   shuts down. Ask whether the ThinkPad has already booted. Use any screen
   evidence already supplied.
2. If still in Linux, follow the [one-time USB boot](../OPERATOR.md#try-the-prepared-usb).
   Leave firmware settings and the internal disk alone. If boot stops,
   capture the last visible screen and consult the
   [diagnostic guide](../README.md#diagnose-the-last-visible-state).
3. Request a photo of OPERATOR LINK or a transcription of SESSION, NEXT,
   VALUE / HEX, status and the PCI, UEFI WIFI, FW and PNVM row. SESSION
   is the eight-hex-digit public label on the ThinkPad. Keep network
   pairing codes private.
4. Check for **7 LOAD** and **8 RUN**. The updated loader passed
   [virtual runs and USB readback](../../../bench/results/X86-LIVE.md).
   The first physical run used the earlier loader. If only six actions
   appear, follow the original recovery sequence in the USB instructions.
5. With LOAD available, follow the [physical test](../OPERATOR.md#load-and-run).
   The operator can use `operator.html`. To compute a code yourself, use
   the prepared Python install from the project root in PowerShell.

   ```powershell
   & "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe" -m harness.x86_operator code SESSION NEXT load x dup mul 3 add
   ```

   Replace both uppercase arguments with the latest observation. Give one
   code at a time and ask what changed. The example preserves VALUE on
   Load, then maps 2B to 73C on Run. For any other starting value compute
   the expected result independently. Supply a different function when
   the operator states a new goal. Confirm it with another input and
   check that the resident function survives Fault and Spin.
6. Stop on any discrepancy and diagnose from the screen. Park ends the
   run. Record confirmed results separately from predictions. Keep
   photographs, private sessions, addresses and machine identifiers out
   of Git. The USB-C test did not establish a data path.
