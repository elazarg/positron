# Worlds

A world is a named, reproducible initial machine state assembled through the
ordinary POSITRON port. It declares which cargo owns each hart and device, the
memory regions shared between components, and the contracts negotiated across
those regions.

Start with the [portable workspace](portable/README.md) on a PC.
`./positron world portable` previews it in QEMU. The standalone USB
build of the same application uses x86-64 firmware directly. The local
model works without a radio, a persistent store or a particular laptop.

The [native workspace](native/README.md) starts with a different grant.
It runs in an ordinary Linux process and can attach the records world
as one optional provider while the editor continues running.
The [browser workspace](tab/README.md) executes the same operator
in a tab with resources supplied by the browser.

Worlds are deliberately outside the gate. They are useful starting points, not
privileged distributions or permanent kernel ABIs. An operator or agent may
inspect, replace, or discard every component while the gate retains the
machine's recovery path.

`interactive` is the first candidate: a four-hart world with an Ethernet
owner, a TCP terminal reflex, and a transport-independent application.

[`unix`](unix/README.md) runs RV64 Linux userspace programs over an
operator-supplied compatibility layer. Its local login and session state
exercise how much can change beneath a running program.

[`dos`](dos/README.md) boots Microsoft MS-DOS 4.00 on a DOSBox-X PC
with persistent storage served through a POSITRON hart. Type `PLAY` in
DOS or use the prompt directly. The dashboard follows the drive.
