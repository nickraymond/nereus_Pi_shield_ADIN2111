"""Step 28 (2026-12-04, Nick's comment on the cover): the bottom-left corner is too crowded.
Removes the "DIMENSIONS: 65.00 x 39.50 x 1.6 mm" texts (the board picture carries the dimensions) and re-sets the
fabrication note as short lines in the freed space, clear of the developer-spec column. Cover .kicad_sch only.
"""
import re

SCH = "Nereus_Pi_Shield_Adin2111.kicad_sch"
t = open(SCH, encoding="utf-8").read()


def drop(t, start):
    i = t.index('\t(text "%s' % start)
    e = t.index("\n\t)\n", i) + 4
    return t[:i] + t[e:]


for s in ("DIMENSIONS:", "65.00 x 39.50 x 1.6 mm"):
    assert t.count('\t(text "%s"' % s) == 1, s
    t = drop(t, s)

h = '\t(text "FABRICATION (JLC order 2026-12-04):"'
assert t.count(h) == 1
i = t.index(h)
e = t.index("\n\t)\n", i) + 4
t = t[:i] + t[i:e].replace(":\"", "\"", 1).replace("(at 25.40 231.50 0)", "(at 25.40 222.50 0)") + t[e:]

b = '\t(text "FR-4 TG155, 6 layers, 1.6 mm, stackup'
assert t.count(b) == 1
i = t.index(b)
e = t.index("\n\t)\n", i) + 4
body = "\\n".join([
    "FR-4 TG155, 6 layers, 1.6 mm thick",
    "Stackup JLC061611-1080E, 1 oz outer / 1 oz inner (table at right)",
    "Vias epoxy filled and capped; smallest via 0.2 mm hole, 0.3 / 0.35 mm pad",
    "Green mask, white silkscreen, surface finish OSP (as ordered)",
    "Assembly: JLC Standard PCBA, both sides",
    "Order details: docs/JLC_ORDER_2026-12-04.md"])
blk = re.sub(r'\(text "[^"]*"', '(text "%s"' % body.replace("\\", "\\\\"), t[i:e], count=1)
blk = blk.replace("(at 25.40 240.60 0)", "(at 25.40 238.80 0)")
assert "238.80" in blk
t = t[:i] + blk + t[e:]
open(SCH, "w", encoding="utf-8").write(t)
print("done")
