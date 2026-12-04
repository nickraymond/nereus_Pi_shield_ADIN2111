"""Step 26: the cover sheet follows the board ordered at JLC on 2026-12-04 (Nick, project thread 2026-12-04: "add
things like layer stack up and thickness to my drawing for future reference. Update the drawing to show the correct
PCBA images").

Run with a python3 that has Pillow (on Nick's Mac: /usr/local/bin/python3), from anywhere:
    python3 step26_cover_2026_12_04.py <out dir for the picture>

1. Renders the board's top and bottom side with kicad-cli (orthographic, with parts) and draws both on one picture
   with dimension lines, 65.00 x 39.50 mm (the Edge.Cuts outline of the production gerber). The picture replaces the
   data of the cover's existing board picture; its place and scale on the sheet stay as they are.
2. Adds the stackup the order names (JLC061611-1080E, read from https://jlcpcb.com/impedance on 2026-12-04 with
   6 layers, 1.6 mm, 1 oz outer, 1 oz inner selected) as a table under EXAMPLE LOADS, and the order's fabrication
   options as a note under DIMENSIONS.
Nothing electrical changes: the cover holds no parts or wires. The board file is only read.
"""
import base64
import io
import os
import re
import subprocess
import sys
import uuid
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
BOARD = os.path.join(HERE, "..", "Nereus_Pi_Shield_Adin2111.kicad_pcb")
SCH = os.path.join(HERE, "..", "Nereus_Pi_Shield_Adin2111.kicad_sch")
KCLI = "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"
OUT = sys.argv[1]
W_MM, H_MM = 65.00, 39.50                  # Edge.Cuts outline (production gerber, x 34.07..99.07, y 39.26..78.76)
IMG_AT = "(at 260.35 111.14)"              # the cover's board picture (the other picture is the CC logo)
SCALE = 0.916592
CANVAS = (3820, 1462)                      # same pixel size as the picture it replaces
DPI = 300.0 / SCALE                        # pixels per inch of sheet
VIEW_W = 80.0                              # width of each board view on the sheet, mm
NOTE = ("Outline 65.00 x 39.50 mm, corners R3.0, 1.6 mm thick, 6 copper layers (stackup JLC061611-1080E). "
        "4 mounting holes 2.75 mm (M2.5) on the Raspberry Pi Zero pattern, 58.0 x 23.0 mm.")
MARK = "PCB STACKUP"

px = lambda v: int(round(v * DPI / 25.4))
font = lambda size: ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", px(size))


def view(side):
    png = os.path.join(OUT, "render_%s.png" % side)
    subprocess.run([KCLI, "pcb", "render", "--side", side, "--width", "2600", "--height", "1800", "--quality", "high", "--background", "transparent",
                    "-o", png, BOARD], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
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
        d.line([(x, y_obj - px(1.0)), (x, y_dim - px(1.5))], fill="black", width=px(0.18))
    d.line([(x0, y_dim), (x1, y_dim)], fill="black", width=px(0.18))
    arrow(d, (x0, y_dim), (-1, 0), px(2.2)); arrow(d, (x1, y_dim), (1, 0), px(2.2))
    f = font(4.2)
    d.text(((x0 + x1 - d.textlength(text, font=f)) / 2, y_dim - px(5.6)), text, fill="black", font=f)


def dim_v(canvas, d, y0, y1, x_obj, x_dim, text, left):
    s = -1 if left else 1
    for y in (y0, y1):
        d.line([(x_obj + s * px(1.0), y), (x_dim + s * px(1.5), y)], fill="black", width=px(0.18))
    d.line([(x_dim, y0), (x_dim, y1)], fill="black", width=px(0.18))
    arrow(d, (x_dim, y0), (0, -1), px(2.2)); arrow(d, (x_dim, y1), (0, 1), px(2.2))
    f = font(4.2)
    tw = int(d.textlength(text, font=f))
    t = Image.new("RGBA", (tw + 4, px(5.4)), (255, 255, 255, 0))
    ImageDraw.Draw(t).text((2, 0), text, fill="black", font=f)
    t = t.rotate(90, expand=True)
    canvas.paste(t, (x_dim - px(1.0) - t.size[0] if left else x_dim + px(1.0), (y0 + y1 - t.size[1]) // 2), t)


sch = open(SCH, encoding="utf-8").read()
if MARK in sch:
    sys.exit("step 26 already applied (the stackup table is on the cover); nothing done")
assert sch.count("\n\t(symbol") == 0 and sch.count("\n\t(wire") == 0, "the cover holds parts or wires"

# 1. picture
os.makedirs(OUT, exist_ok=True)
canvas = Image.new("RGB", CANVAS, "white")
d = ImageDraw.Draw(canvas)
top, bot = view("top"), view("bottom")
vw, vh = top.size
assert abs(vw / vh - W_MM / H_MM) < 0.02, "render is not the bare outline (%.3f vs %.3f)" % (vw / vh, W_MM / H_MM)
gap = (canvas.size[0] - 2 * vw) // 3
y0 = px(20)
for i, (im, name) in enumerate(((top, "TOP VIEW"), (bot, "BOTTOM VIEW (seen from below)"))):
    x0 = gap + i * (vw + gap)
    canvas.paste(im, (x0, y0), im)
    dim_h(d, x0, x0 + vw, y0, y0 - px(9), "%.2f mm" % W_MM)
    dim_v(canvas, d, y0, y0 + vh, x0 if i == 0 else x0 + vw, x0 - px(7) if i == 0 else x0 + vw + px(7),
          "%.2f mm" % H_MM, left=(i == 0))
    f = font(5.0)
    d.text((x0 + (vw - d.textlength(name, font=f)) / 2, y0 + vh + px(5)), name, fill="black", font=f)
f = font(3.2)
d.text(((canvas.size[0] - d.textlength(NOTE, font=f)) / 2, y0 + vh + px(16)), NOTE, fill="black", font=f)
small = canvas.quantize(colors=128, method=Image.MEDIANCUT, dither=Image.NONE)
buf = io.BytesIO()
small.save(buf, format="PNG", optimize=True)
open(os.path.join(OUT, "cover_views_2026-12-04.png"), "wb").write(buf.getvalue())
b64 = base64.b64encode(buf.getvalue()).decode()
lines = [b64[i:i + 76] for i in range(0, len(b64), 76)]
data = '(data "%s"\n' % lines[0] + "".join('\t\t\t"%s"\n' % ln for ln in lines[1:]) + "\t\t)"

i = sch.index("\n\t(image\n\t\t%s" % IMG_AT)
s = sch.index("(data ", i)
e = sch.index("\n\t\t)", s) + len("\n\t\t)")
assert "(scale %s)" % SCALE in sch[i:s]
new = sch[:s] + data + sch[e:]


# 2. stackup table and fabrication note
def cell(text, x, y, w, h, bold=False):
    b = "\n\t\t\t\t\t\t(bold yes)" if bold else ""
    return ('\t\t\t(table_cell "%s"\n\t\t\t\t(exclude_from_sim no)\n\t\t\t\t(at %.2f %.2f 0)\n\t\t\t\t(size %.2f %.2f)\n'
            '\t\t\t\t(margins 0.6 0.6 0.6 0.6)\n\t\t\t\t(span 1 1)\n\t\t\t\t(fill\n\t\t\t\t\t(type none)\n\t\t\t\t)\n'
            '\t\t\t\t(effects\n\t\t\t\t\t(font\n\t\t\t\t\t\t(size 1.27 1.27)%s\n\t\t\t\t\t)\n\t\t\t\t\t(justify left top)\n'
            '\t\t\t\t)\n\t\t\t\t(uuid "%s")\n\t\t\t)\n') % (text, x, y, w, h, b, uuid.uuid4())


ROWS = [("Layer", "Material", "Thickness, mm"),
        ("L1 top", "Copper 1 oz", "0.035"),
        ("Prepreg", "1080 + 1080", "0.084 + 0.069"),
        ("L2 / core / L3", "Cu 1 oz / FR-4 / Cu 1 oz", "0.030 / 0.45 / 0.030"),
        ("Prepreg", "1080 + 1080", "0.069 + 0.069"),
        ("L4 / core / L5", "Cu 1 oz / FR-4 / Cu 1 oz", "0.030 / 0.45 / 0.030"),
        ("Prepreg", "1080 + 1080", "0.069 + 0.084"),
        ("L6 bottom", "Copper 1 oz", "0.035")]
X0, Y0, COLS, H0, H = 305.0, 219.0, (24.0, 40.0, 36.0), 3.4, 3.2
cells, y = [], Y0
for r, row in enumerate(ROWS):
    h = H0 if r == 0 else H
    x = X0
    for c, text in enumerate(row):
        cells.append(cell(text, x, y, COLS[c], h, bold=(r == 0)))
        x += COLS[c]
    y += h
table = ('\t(table\n\t\t(column_count 3)\n\t\t(border\n\t\t\t(external yes)\n\t\t\t(header yes)\n\t\t\t(stroke\n'
         '\t\t\t\t(width 0)\n\t\t\t\t(type solid)\n\t\t\t)\n\t\t)\n\t\t(separators\n\t\t\t(rows yes)\n\t\t\t(cols yes)\n'
         '\t\t\t(stroke\n\t\t\t\t(width 0)\n\t\t\t\t(type solid)\n\t\t\t)\n\t\t)\n\t\t(column_widths %s)\n'
         '\t\t(row_heights %s)\n\t\t(uuid "%s")\n\t\t(cells\n%s\t\t)\n\t)\n') % (
    " ".join("%g" % w for w in COLS), " ".join("%g" % (H0 if r == 0 else H) for r in range(len(ROWS))),
    uuid.uuid4(), "".join(cells))


def text(s, x, y, size, bold=False):
    b = "\n\t\t\t\t(thickness %.4f)\n\t\t\t\t(bold yes)" % (size / 5) if bold else ""
    return ('\t(text "%s"\n\t\t(exclude_from_sim no)\n\t\t(at %.2f %.2f 0)\n\t\t(effects\n\t\t\t(font\n'
            '\t\t\t\t(size %.3f %.3f)%s\n\t\t\t)\n\t\t\t(justify left bottom)\n\t\t)\n\t\t(uuid "%s")\n\t)\n') % (
        s, x, y, size, size, b, uuid.uuid4())


head = text("%s  JLC061611-1080E  (6 layers, 1.6 mm, 1 oz outer / 1 oz inner)" % MARK, X0, Y0 - 0.8, 1.524, bold=True)
fab = text("FABRICATION (JLC order 2026-12-04):", 25.4, 231.5, 1.524, bold=True)
fab += text("FR-4 TG155, 6 layers, 1.6 mm, stackup JLC061611-1080E, 1 oz outer / 1 oz inner. Vias epoxy filled and capped;\\n"
            "smallest via 0.2 mm hole (0.3 / 0.35 mm pad). Green mask, white silkscreen, surface finish as ordered (OSP).\\n"
            "Assembly: JLC Standard PCBA, both sides. Order details: docs/JLC_ORDER_2026-12-04.md", 25.4, 240.6, 1.524)
anchor = "\t(sheet\n"
assert new.count(anchor) == 1
new = new.replace(anchor, head + table + fab + anchor)
open(SCH, "w", encoding="utf-8").write(new)
print("picture %d x %d px, %d kB; table ends at y %.2f; sheet %+d kB" % (
    canvas.size[0], canvas.size[1], len(buf.getvalue()) // 1024, y, (len(new) - len(sch)) // 1024))
