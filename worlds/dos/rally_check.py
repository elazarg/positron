"""Screen coordinates and glass count for the original standalone PRISM."""
class Check:
    def __call__(self, screen, now):
        pixel = screen.pixel
        bat = [x for x in range(320) if pixel(x, 184) == 0x55ffff]
        if len(bat) != 44 or pixel(5, 13) != 0x5555ff:
            return dict(status="unrecognized")
        bricks = sum(pixel(x, 33 + 12*y) == color
                     for y, color in enumerate((0xff55ff, 0xff5555, 0xffff55, 0x55ff55, 0x55ffff))
                     for x in range(23, 320, 30))
        # Use the yellow 4x4 block below the glass. Exclude the status banner.
        target = height = None
        for y in range(88, 194, 3):
            if 125 <= y < 133:
                continue
            x = next((x for x in range(5, 315, 3) if pixel(x, y) == 0xffff55), None)
            if x is not None:
                while x and pixel(x-1, y) == 0xffff55:
                    x -= 1
                target, height = x, y
                break
        return dict(status="observing", player=bat[0], target=target, center=(len(bat)-4)//2,
                    height=height, hits=50-bricks)
