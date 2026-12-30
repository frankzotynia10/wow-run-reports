"""The tray icon: the Mayfair Labs mark, which is never changed, with a small badge in the corner for a state."""
import os

from PIL import Image, ImageDraw

from .render import BRAND

SIZE = 256
# Brand colors: door, portland, mist, gaslight.
DOOR, PORTLAND, MIST, GASLIGHT = "#17181a", "#f4f4f4", "#bfc1c1", "#ffbb33"


def draw(state):
    """state: "watching", "writing", "problem" or "paused". Each badge has its own shape, not only its own color."""
    with Image.open(os.path.join(BRAND, "app.ico")) as file:
        icon = file.convert("RGBA").resize((SIZE, SIZE))
    if state == "watching":    # quiet until there is something to say
        return icon
    pen = ImageDraw.Draw(icon)
    pen.ellipse((112, 112, 255, 255), fill=DOOR)
    pen.ellipse((124, 124, 255, 255), fill={"writing": PORTLAND, "problem": GASLIGHT, "paused": MIST}[state])
    if state == "writing":
        for x in (150, 189, 228):
            pen.ellipse((x - 14, 175, x + 14, 203), fill=DOOR)
    elif state == "problem":
        pen.rounded_rectangle((177, 142, 201, 200), 10, fill=DOOR)
        pen.ellipse((176, 212, 202, 238), fill=DOOR)
    else:
        for x in (160, 199):
            pen.rounded_rectangle((x, 154, x + 21, 226), 6, fill=DOOR)
    return icon
