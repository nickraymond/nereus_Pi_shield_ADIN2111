"""Step 27 (2026-12-04): the cover's stackup table gets one row per KiCad stackup layer, with the KiCad layer name
(F.Cu, dielectric 1, In1.Cu ... B.Cu) next to JLC's layer and material for JLC061611-1080E (Nick's request).

Replaces the table step 26 put under the "PCB STACKUP" heading; moves the heading up 2 mm so the taller table
clears the title block. Run from the KiCad project folder with KiCad closed. Edits the cover .kicad_sch only.
"""
import uuid

SCH = "Nereus_Pi_Shield_Adin2111.kicad_sch"
MARK = "PCB STACKUP  JLC061611-1080E"
t = open(SCH, encoding="utf-8").read()
assert t.count(MARK) == 1, "run step 26 first"
assert "dielectric 5" not in t, "already applied"

# heading: y 218.20 -> 216.20
h = t.index('\t(text "' + MARK)
he = t.index("\n\t)\n", h) + 4
head = t[h:he]
assert "(at 305.00 218.20 0)" in head
t = t[:h] + head.replace("(at 305.00 218.20 0)", "(at 305.00 216.20 0)") + t[he:]
he = h + len(head)

# old table: the first (table after the heading
s = t.index("\t(table\n", he)
e = t.index("\n\t)\n", t.index("\t\t(cells\n", s)) + 4
assert "L2 / core / L3" in t[s:e]

# Layer names and types are the board file's stackup; materials and thicknesses are JLC061611-1080E
# (jlcpcb.com/impedance, 6 layers, 1.6 mm, 1 oz outer / 1 oz inner).
ROWS = [("KiCad layer", "JLC layer", "Material", "Thickness, mm"),
        ("F.Cu", "L1 top", "Copper 1 oz", "0.035"),
        ("dielectric 1", "Prepreg", "1080 + 1080", "0.084 + 0.069"),
        ("In1.Cu", "L2", "Copper 1 oz", "0.030"),
        ("dielectric 2", "Core", "FR-4", "0.45"),
        ("In2.Cu", "L3", "Copper 1 oz", "0.030"),
        ("dielectric 3", "Prepreg", "1080 + 1080", "0.069 + 0.069"),
        ("In3.Cu", "L4", "Copper 1 oz", "0.030"),
        ("dielectric 4", "Core", "FR-4", "0.45"),
        ("In4.Cu", "L5", "Copper 1 oz", "0.030"),
        ("dielectric 5", "Prepreg", "1080 + 1080", "0.069 + 0.084"),
        ("B.Cu", "L6 bottom", "Copper 1 oz", "0.035")]
X0, Y0, COLS, H0, H, F = 305.0, 217.0, (24.0, 20.0, 26.0, 30.0), 2.9, 2.55, 1.1


def cell(text, x, y, w, hh, bold=False):
    b = "\n\t\t\t\t\t\t(bold yes)" if bold else ""
    return ('\t\t\t(table_cell "%s"\n\t\t\t\t(exclude_from_sim no)\n\t\t\t\t(at %.2f %.2f 0)\n\t\t\t\t(size %.2f %.2f)\n'
            '\t\t\t\t(margins 0.5 0.5 0.5 0.5)\n\t\t\t\t(span 1 1)\n\t\t\t\t(fill\n\t\t\t\t\t(type none)\n\t\t\t\t)\n'
            '\t\t\t\t(effects\n\t\t\t\t\t(font\n\t\t\t\t\t\t(size %.2f %.2f)%s\n\t\t\t\t\t)\n\t\t\t\t\t(justify left top)\n'
            '\t\t\t\t)\n\t\t\t\t(uuid "%s")\n\t\t\t)\n') % (text, x, y, w, hh, F, F, b, uuid.uuid4())


cells, y = [], Y0
for r, row in enumerate(ROWS):
    hh = H0 if r == 0 else H
    x = X0
    for c, text in enumerate(row):
        cells.append(cell(text, x, y, COLS[c], hh, bold=(r == 0)))
        x += COLS[c]
    y += hh
table = ('\t(table\n\t\t(column_count %d)\n\t\t(border\n\t\t\t(external yes)\n\t\t\t(header yes)\n\t\t\t(stroke\n'
         '\t\t\t\t(width 0)\n\t\t\t\t(type solid)\n\t\t\t)\n\t\t)\n\t\t(separators\n\t\t\t(rows yes)\n\t\t\t(cols yes)\n'
         '\t\t\t(stroke\n\t\t\t\t(width 0)\n\t\t\t\t(type solid)\n\t\t\t)\n\t\t)\n\t\t(column_widths %s)\n'
         '\t\t(row_heights %s)\n\t\t(uuid "%s")\n\t\t(cells\n%s\t\t)\n\t)\n') % (
    len(COLS), " ".join("%g" % w for w in COLS),
    " ".join("%g" % (H0 if r == 0 else H) for r in range(len(ROWS))), uuid.uuid4(), "".join(cells))
t = t[:s] + table + t[e:]
open(SCH, "w", encoding="utf-8").write(t)
print("table %d rows, x %.1f to %.1f, y %.2f to %.2f" % (len(ROWS), X0, X0 + sum(COLS), Y0, y))
