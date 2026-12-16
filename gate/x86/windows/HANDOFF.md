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

## Repeating the experiment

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
4. At READY with NEXT 1 and value 43 (hex 2B), try Add 8. Calculate the
   code from the actual SESSION and NEXT in `gate/x86/operator.html` or
   from the project root in PowerShell with the prepared Python install.

   ```powershell
   & "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe" -m harness.x86_operator code SESSION NEXT add 8
   ```

   Replace both uppercase arguments. Give the operator one code to type
   on the ThinkPad and ask what changed. Expect NEXT 2 and hex 33. A
   deliberate repeat should be rejected without advancing. If already
   in progress, work from the latest observed state.
5. Try Fault, Spin and a fresh Add, checking recovery after each step.
   On a mismatch stop issuing codes and diagnose from the screen. Park
   ends the run. Record confirmed results separately from predictions.
   Exclude photos, session labels and machine identifiers from Git.

An observation can inform the next command or a source change on Windows.
This image accepts only the [six operations](../OPERATOR.md). Changing
the source on Windows cannot patch the currently booted ThinkPad.
