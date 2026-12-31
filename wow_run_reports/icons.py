"""The tray icon: the Mayfair Labs mark, which is never changed, with a small badge in the corner for a state."""
import os

from PIL import Image, ImageDraw

from .render import BRAND

SIZE = 256
# Brand colors: door, portland, mist, gaslight.
DOOR, PORTLAND, MIST, GASLIGHT = "#17181a", "#f4f4f4", "#bfc1c1", "#ffbb33"
# Not brand colors: the traffic light for the link to a server, in the greens and reds of the reviews.
GREEN, RED = "#16a34a", "#d1343b"


def draw(state):
    """state: "watching", "writing", "problem" or "paused", or with a server "connected", "warning" or "offline".
    Each badge has its own shape, not only its own color."""
    with Image.open(os.path.join(BRAND, "app.ico")) as file:
        icon = file.convert("RGBA").resize((SIZE, SIZE))
    if state == "watching":    # quiet until there is something to say
        return icon
    pen = ImageDraw.Draw(icon)
    pen.ellipse((112, 112, 255, 255), fill=DOOR)
    pen.ellipse((124, 124, 255, 255), fill={"writing": PORTLAND, "problem": GASLIGHT, "paused": MIST, "connected": GREEN,
                                            "warning": GASLIGHT, "offline": RED}[state])
    if state == "writing":
        for x in (150, 189, 228):
            pen.ellipse((x - 14, 175, x + 14, 203), fill=DOOR)
    elif state == "connected":    # a check mark
        pen.line((156, 192, 182, 218, 226, 166), fill=PORTLAND, width=20, joint="curve")
    elif state == "offline":      # a bar, like a no-entry sign
        pen.rounded_rectangle((152, 178, 228, 202), 8, fill=PORTLAND)
    elif state in ("problem", "warning"):
        pen.rounded_rectangle((177, 142, 201, 200), 10, fill=DOOR)
        pen.ellipse((176, 212, 202, 238), fill=DOOR)
    else:
        for x in (160, 199):
            pen.rounded_rectangle((x, 154, x + 21, 226), 6, fill=DOOR)
    return icon
