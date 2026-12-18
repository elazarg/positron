"""Local, short-lived QR for the authorized client trial. Run as the desktop user."""

import json
import secrets
import subprocess
import tkinter as tk
from pathlib import Path

import qrcode


def invitation():
    suffix, password = secrets.token_hex(4), secrets.token_urlsafe(24)
    qr = qrcode.QRCode(border=4)
    qr.add_data(f"WIFI:T:WPA;S:DIRECT-{suffix}-POSITRON;P:{password};;")
    return f"{suffix} {password}\n", qr.get_matrix()


def show(root, proc, matrix):
    size = len(matrix)
    scale = min(
        13,
        (root.winfo_screenheight() - 250) // size,
        (root.winfo_screenwidth() - 60) // size,
    )
    root.title("POSITRON  /  Direct Wi-Fi")
    root.configure(background="#092232")
    root.attributes("-topmost", True)
    tk.Label(
        root,
        text="Scan with the Pixel and tap Join",
        font=("Sans", 17, "bold"),
        bg="#092232",
        fg="white",
    ).pack(pady=18)
    canvas = tk.Canvas(
        root, width=size * scale, height=size * scale, highlightthickness=0, bg="white"
    )
    canvas.pack(padx=24)
    for y, row in enumerate(matrix):
        for x, filled in enumerate(row):
            if filled:
                canvas.create_rectangle(
                    x * scale,
                    y * scale,
                    (x + 1) * scale,
                    (y + 1) * scale,
                    fill="black",
                    width=0,
                )
    label = tk.Label(root, bg="#092232", fg="#99efd4", font=("Sans", 13))
    label.pack(pady=16)

    def tick(seconds=120):
        if seconds <= 0 or proc.poll() is not None:
            root.quit()
            return
        label.configure(
            text=f"Local Wi-Fi only   /   No Internet   /   {seconds:.0f} s"
        )
        root.after(500, tick, seconds - 0.5)

    tick()
    root.protocol("WM_DELETE_WINDOW", root.quit)
    root.deiconify()
    root.mainloop()


def main():
    ticket, matrix = invitation()
    root = tk.Tk()
    root.withdraw()
    helper = Path(__file__).resolve().with_name("wifi_direct.py")
    with subprocess.Popen(
        [
            "pkexec",
            "--disable-internal-agent",
            "/usr/bin/python3",
            "-I",
            "-S",
            str(helper),
            "--client",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as proc:
        try:
            proc.stdin.write(ticket)
            proc.stdin.flush()
            ready = proc.stdout.readline()
            if ready and json.loads(ready) == {"ready_mhz": 2412}:
                print(ready, end="", flush=True)
                show(root, proc, matrix)
            elif ready:
                print(ready, end="", flush=True)
        finally:
            root.destroy()
            proc.stdin.close()
            print(proc.stdout.read(), end="", flush=True)
        if proc.wait():
            raise SystemExit("Group trial incomplete")


if __name__ == "__main__":
    main()
