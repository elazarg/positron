"""Observe the ship, beam and clearances in DRIFT using displayed colors."""
class Check:
    def __init__(self):
        self.previous = 0
        self.gates = 0

    def __call__(self, screen, now):
        pixel = screen.pixel
        ship = [x for x in range(10, 310) if pixel(x, 171) == 0xffffff]
        y = next((r for r in range(18, 184) if pixel(10, r) == 0xff55ff), None)
        if y is None or len(ship) != 1:
            return dict(status="unrecognized")
        edges = [x for x in range(10, 310) if pixel(x, y) == 0xffffff]
        if len(edges) != 2 or edges[1] - edges[0] != 81:
            return dict(status="unrecognized")
        target = edges[1]-40
        if y < 60 and self.previous > 120:
            self.gates += 1
        self.previous = y
        return dict(status="observing", player=ship[0], target=target, center=0, height=y, gates=self.gates)
