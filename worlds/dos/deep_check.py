"""External check for Deep Relay using only its displayed board, in both versions."""


class Check:
    def __init__(self):
        self.unsupported = {}
        self.descents = 0
        self.crossings = 0

    def __call__(self, screen, now):
        def at(x, y, dx=2, dy=3):
            return screen.pixel(10+x*10+dx, 16+y*10+dy)

        if any(at(x, 15) != 0x555555 for x in (0, 9, 19, 29)):
            self.unsupported.clear()
            return dict(status="unrecognized")
        # The end banner covers both indestructible ladders and uses the
        # sentry color for text. Do not score a frozen or occluded board.
        if all(at(x, 6) == 0 for x in (7, 20)):
            self.unsupported.clear()
            return dict(status="unrecognized", reason="board covered", descents=self.descents,
                        crossings=self.crossings)
        enemies = {(x, y) for y in range(5, 15) for x in range(5, 26)
                   if at(x, y) == 0xff5555 and at(x, y, 6, 6) == 0xff5555}
        holes = {(x, y) for y in (6, 9, 12) for x in range(5, 26)
                 if at(x, y) == 0 and at(x, y, 6, 6) == 0}
        falling = {(x, y) for x, y in enemies if (x, y+1) in holes}
        evidence = None
        for x, y in self.unsupported:
            if (x, y) in falling and now - self.unsupported[x, y] > .24:
                evidence = [x, y]
            if (x-1, y) in enemies or (x+1, y) in enemies:
                evidence = [x, y]
                self.crossings += 1
            if (x, y+1) in enemies or (x, y+2) in enemies:
                self.descents += 1
        self.unsupported = {p: self.unsupported.get(p, now) for p in falling}
        return dict(status="failed" if evidence else "observing", sentries=sorted(enemies),
                    holes=sorted(holes), unsupported=evidence, descents=self.descents, crossings=self.crossings)
