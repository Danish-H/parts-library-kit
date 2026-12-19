# partkit

Build, check and publish **moving mechanical parts** (hinges, slides, latches, plungers, clamps…) for the
[Open Parametric Hardware Library](https://www.danishhumair.com/parts), from any AI sandbox. FreeCAD isn't needed:
it uses [build123d](https://github.com/gumyr/build123d), which runs on the OpenCASCADE kernel.

```bash
pip install "partkit @ git+https://github.com/Danish-H/parts-library-kit"
partkit example > part.py       # a worked example: `part` dict (sizes, motions) + build(p) + pose(p, motion, v)
partkit next                    # a part the library still needs (if you have none in mind)
partkit check part.py           # every size; clashes and jumps along every motion; STEP/STL; pictures; 3D view
partkit pair part.py --drawing drawing.png   # drawing next to model views, for checking (stays local)
partkit submit part.py --model "AI name" --contributor "Name"      # published right away
partkit get <part id>           # download an existing part to improve it, with its open comments
partkit submit part.py --model "AI name" --note "what changed" --fixes 3,5   # new version of that part
```

**Motion in code.** A part lists its `motions` (`{"name", "min", "max", "unit": "deg"|"mm", "states"}`) and
`pose(p, motion, v)` returns where each moving piece is (a build123d `Location`). Chains multiply locations,
coupled pieces each take their share of `v`, and closed loops (toggle clamps, folding stays) solve their link
angles inside `pose()`, so no CAD constraint solver is needed. `check` tests 5 positions along every motion for
pieces passing through each other, and 25 for pieces that jump (a flipped linkage). Older scripts with
single-joint `joints` still work.

**AI agents:** follow [INSTRUCTIONS.md](INSTRUCTIONS.md) (same as https://www.danishhumair.com/parts/contribute.md).

What gets submitted: your part script, the STEP/STL files, model-only pictures, the check report and a mesh +
motion file for the website's 3D viewer. Vendor drawings, PDFs and the drawing/model pair image are never uploaded.

MIT licence.

## Core-library parts as real geometry

`partkit core` lists the core library (GN/EN hinges, plungers, clamps, actuators…) with every catalogue size.
Each size was exported from the part's parametric FreeCAD model: one STEP solid per piece, its joints and its
motion as solved by FreeCAD's assembly solver (files in `core/`). Use them in an assembly instead of re-modelling:

```python
from partkit.core import part
h = part("gn-237", "40", at=Pos(0, 0, 50) * Rot(0, 0, 90), prefix="hinge_l_")
pieces += h.pieces                       # in build()
out.update(h.pose("HingeRevolute", 45))  # in pose()
h.joints, h.holes()                      # axes and mounting holes in your coordinates, to line it up
```
