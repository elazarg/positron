"""Optional presentation for POSITRON's own views. No commands or session state."""

from pathlib import Path

from harness.cockpit import scene

# Use the physical observer's dark-surface colors. Paper and plot colors
# belong to each application.
COLORS = {
    "navy": f"#{scene.BG:06x}",
    "panel": f"#{scene.PANEL:06x}",
    "line": f"#{scene.BORDER:06x}",
    "text": f"#{scene.TEXT:06x}",
    "sub": f"#{scene.SUB:06x}",
    "info": f"#{scene.CYAN:06x}",
    "confirmed": f"#{scene.GREEN:06x}",
    "attention": f"#{scene.AMBER:06x}",
    "fault": f"#{scene.RED:06x}",
}


def web_assets():
    """Both loopback servers deliver the same two read-only assets."""
    variables = "".join(f"--px-{key}:{value};" for key, value in COLORS.items())
    style = Path(__file__).with_name("monitor.css").read_text(encoding="utf-8")
    mark = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 32">
  <ellipse cx="21" cy="17" rx="19" ry="8" transform="rotate(-20 21 17)"
           stroke="{COLORS["info"]}" stroke-width="2" fill="none"/>
  <path d="M16.5 17h9" stroke="{COLORS["text"]}" stroke-width="2.5"/>
  <circle cx="39" cy="10" r="6" fill="{COLORS["navy"]}"/>
  <path d="M34 10h10M39 5v10" stroke="{COLORS["confirmed"]}" stroke-width="2.8"/>
</svg>"""
    return {
        "monitor.css": ("text/css", (":root{" + variables + "}\n" + style).encode()),
        "positron.svg": ("image/svg+xml", mark.encode()),
    }
