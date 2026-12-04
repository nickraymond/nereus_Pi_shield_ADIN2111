"""Step 29 (2026-12-04, Nick's comment on the cover picture): larger board views, no outline note under them, and on
the bottom view the mounting holes dimensioned (spacing and drill) in place of the outline size.

Run with a python3 that has Pillow (on Nick's Mac: /usr/local/bin/python3):
    python3 step29_cover_views_larger.py <out dir for the picture>
Replaces the data of the cover's board picture (same place, scale and pixel size). The board file is only read.

Facts from the board file: Edge.Cuts x 113.47..178.47 (65.00 mm), y 89.34..128.84 (39.50 mm); H1..H4 at
x 116.97 / 174.97, y 92.84 / 115.84 (58.00 x 23.00 mm, 3.50 mm in from the left, right and top edges); drill 2.7 mm
(MountingHole_2.7mm_M2.5); corner arcs R 3.00 (e.g. end 116.47 89.34 from the left edge 113.47).
"""
import base64
import io
import os
import subprocess
import sys
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
BOARD = os.path.join(HERE, "..", "Nereus_Pi_Shield_Adin2111.kicad_pcb")
SCH = os.path.join(HERE, "..", "Nereus_Pi_Shield_Adin2111.kicad_sch")
KCLI = "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"
OUT = sys.argv[1]
W_MM, H_MM = 65.00, 39.50
RADIUS = 3.0                                                   # Edge.Cuts corner arcs
HOLES_X, HOLES_Y, DRILL = (3.50, 61.50), (3.50, 26.50), 2.7   # from the board's left / top edge, mm
IMG_AT = "(at 260.35 111.14)"
SCALE = 0.916592
CANVAS = (3820, 1462)
DPI = 300.0 / SCALE
VIEW_W = 112.0

px = lambda v: int(round(v * DPI / 25.4))
font = lambda size: ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", px(size))
LW = px(0.18)


def view(side):
    png = os.path.join(OUT, "render_%s.png" % side)
    subprocess.run([KCLI, "pcb", "render", "--side", side, "--width", "3600", "--height", "2400", "--quality", "high",
                    "--background", "transparent", "-o", png, BOARD],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    im = Image.open(png).convert("RGBA")
    im = im.crop(im.getchannel("A").point(lambda a: 255 if a > 200 else 0).getbbox())
    w = px(VIEW_W)
    return im.resize((w, int(round(w * im.size[1] / im.size[0]))), Image.LANCZOS)


def arrow(d, tip, direction, size):
    x, y = tip
    dx, dy = direction
    d.polygon([(x, y), (x - dx * size - dy * size * 0.3, y - dy * size - dx * size * 0.3),
               (x - dx * size + dy * size * 0.3, y - dy * size + dx * size * 0.3)], fill="black")


def dim_h(d, x0, x1, y_obj, y_dim, text):
    for x in (x0, x1):
        d.line([(x, y_obj - px(1.0)), (x, y_dim - px(1.5))], fill="black", width=LW)
    d.line([(x0, y_dim), (x1, y_dim)], fill="black", width=LW)
    arrow(d, (x0, y_dim), (-1, 0), px(2.2)); arrow(d, (x1, y_dim), (1, 0), px(2.2))
    f = font(4.2)
    d.text(((x0 + x1 - d.textlength(text, font=f)) / 2, y_dim - px(5.6)), text, fill="black", font=f)


def dim_v(canvas, d, y0, y1, x_obj, x_dim, text, left):
    s = -1 if left else 1
    for y in (y0, y1):
        d.line([(x_obj + s * px(1.0), y), (x_dim + s * px(1.5), y)], fill="black", width=LW)
    d.line([(x_dim, y0), (x_dim, y1)], fill="black", width=LW)
    arrow(d, (x_dim, y0), (0, -1), px(2.2)); arrow(d, (x_dim, y1), (0, 1), px(2.2))
    f = font(4.2)
    tw = int(d.textlength(text, font=f))
    t = Image.new("RGBA", (tw + 4, px(5.4)), (255, 255, 255, 0))
    ImageDraw.Draw(t).text((2, 0), text, fill="black", font=f)
    t = t.rotate(90, expand=True)
    canvas.paste(t, (x_dim - px(1.0) - t.size[0] if left else x_dim + px(1.0), (y0 + y1 - t.size[1]) // 2), t)


sch = open(SCH, encoding="utf-8").read()
os.makedirs(OUT, exist_ok=True)
canvas = Image.new("RGB", CANVAS, "white")
d = ImageDraw.Draw(canvas)
top, bot = view("top"), view("bottom")
vw, vh = top.size
assert abs(vw / vh - W_MM / H_MM) < 0.02, "render is not the bare outline (%.3f vs %.3f)" % (vw / vh, W_MM / H_MM)
k = vw / W_MM                                   # px per board mm
left_x = px(16)
right_x = CANVAS[0] - px(18) - vw
y0 = (CANVAS[1] - vh) // 2 - px(2)
f_lbl = font(5.0)

# top view: outline dimensions
canvas.paste(top, (left_x, y0), top)
dim_h(d, left_x, left_x + vw, y0, y0 - px(9), "%.2f mm" % W_MM)
dim_v(canvas, d, y0, y0 + vh, left_x, left_x - px(7), "%.2f mm" % H_MM, left=True)
# corner radius callout from the lower left corner (Edge.Cuts arc mid 114.349 / 127.961: R 3.00)
cx, cy = left_x + int(round(0.879 * k)), y0 + int(round(38.621 * k))
ex, ey = left_x + px(10), y0 + vh + px(7)
d.line([(cx, cy), (ex, ey)], fill="black", width=LW)
call = "4x R%.1f mm" % RADIUS
f_c = font(4.2)
d.line([(ex, ey), (ex + d.textlength(call, font=f_c) + px(1), ey)], fill="black", width=LW)
d.text((ex + px(0.5), ey - px(5.4)), call, fill="black", font=f_c)
name = "TOP VIEW"
d.text((left_x + (vw - d.textlength(name, font=f_lbl)) / 2, y0 + vh + px(5)), name, fill="black", font=f_lbl)

# bottom view (seen from below: mirrored in x; the hole pattern is symmetric in x, so the same offsets)
canvas.paste(bot, (right_x, y0), bot)
hx = [right_x + int(round((W_MM - x) * k)) for x in HOLES_X]
hy = [y0 + int(round(y * k)) for y in HOLES_Y]
hx.sort()
r = int(round(DRILL / 2 * k))
for x in hx:
    for y in hy:
        d.ellipse([x - r - px(0.6), y - r - px(0.6), x + r + px(0.6), y + r + px(0.6)], outline="black", width=LW)
        d.line([(x - r - px(2), y), (x + r + px(2), y)], fill="black", width=max(1, LW // 2))
        d.line([(x, y - r - px(2)), (x, y + r + px(2))], fill="black", width=max(1, LW // 2))
dim_h(d, hx[0], hx[1], hy[0] - r - px(2), y0 - px(9), "%.2f mm" % (HOLES_X[1] - HOLES_X[0]))
dim_v(canvas, d, hy[0], hy[1], hx[1] + r + px(2), right_x + vw + px(7), "%.2f mm" % (HOLES_Y[1] - HOLES_Y[0]), left=False)
# drill callout from the lower left hole, down and out to the left, into the gap between the views
cx, cy = hx[0], hy[1]
ex, ey = right_x - px(4), y0 + vh + px(7)
d.line([(cx - int(r * 0.7), cy + int(r * 0.7)), (ex, ey)], fill="black", width=LW)
call = "4x \u00d8 %.1f mm (M2.5)" % DRILL
f_c = font(4.2)
tw = d.textlength(call, font=f_c)
d.line([(ex, ey), (ex - tw - px(1), ey)], fill="black", width=LW)
d.text((ex - tw, ey - px(5.4)), call, fill="black", font=f_c)
name = "BOTTOM VIEW (seen from below)"
d.text((right_x + (vw - d.textlength(name, font=f_lbl)) / 2, y0 + vh + px(5)), name, fill="black", font=f_lbl)

small = canvas.quantize(colors=160, method=Image.MEDIANCUT, dither=Image.NONE)
buf = io.BytesIO()
small.save(buf, format="PNG", optimize=True)
open(os.path.join(OUT, "cover_views_step29.png"), "wb").write(buf.getvalue())
b64 = base64.b64encode(buf.getvalue()).decode()
lines = [b64[i:i + 76] for i in range(0, len(b64), 76)]
data = '(data "%s"\n' % lines[0] + "".join('\t\t\t"%s"\n' % ln for ln in lines[1:]) + "\t\t)"
i = sch.index("\n\t(image\n\t\t%s" % IMG_AT)
s = sch.index("(data ", i)
e = sch.index("\n\t\t)", s) + len("\n\t\t)")
assert "(scale %s)" % SCALE in sch[i:s]
open(SCH, "w", encoding="utf-8").write(sch[:s] + data + sch[e:])
print("views %.0f mm wide; picture %d kB" % (VIEW_W, len(buf.getvalue()) // 1024))
