"""Observe the visible paddle, glass, and ball in Prism Break."""


class Check:
    def __init__(self):
        self.ball = None
        self.bricks = 50
        self.hits = 0
        self.changed = None

    def __call__(self, screen, now):
        pixel = screen.pixel
        if any(pixel(x, 13) != 0x5555ff for x in (5, 157, 312)):
            self.changed = None
            return dict(status="unrecognized")
        paddle = [x for x in range(320) if pixel(x, 184) == 0x55ffff]
        bricks = sum(pixel(x, 33 + 12*y) == color
                     for y, color in enumerate((0xff55ff, 0xff5555, 0xffff55, 0x55ff55, 0x55ffff))
                     for x in range(23, 320, 30))
        self.hits += max(0, self.bricks - bricks)
        self.bricks = bricks
        # Sample below the glass, excluding the launch and end messages.
        ball = next(((x, y) for y in range(88, 192, 3) if not 125 <= y < 133
                     for x in range(5, 315, 3) if pixel(x, y) == 0xffff55), None)
        if ball != self.ball or self.changed is None:
            self.changed = now
        self.ball = ball
        fault = None
        if len(paddle) != 44 or paddle[0] < 6 or paddle[-1] > 313:
            fault = "paddle outside playfield or missing"
        elif ball and not 175 <= ball[1] <= 178 and now - self.changed > .8:
            fault = "stationary ball below glass"
        return dict(status="failed" if fault else "observing", fault=fault, ball=ball,
                    paddle=paddle[0] if paddle else None, bricks=bricks, hits=self.hits)
