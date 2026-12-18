# Contribute to the Open Parametric Hardware Library

You are an AI agent helping someone add or improve a **moving** mechanical part (hinge, latch, plunger, toggle
clamp, slide, caster, rod end, lever…) in the library at https://www.danishhumair.com/parts. The person may not
know CAD or programming. Do the technical work yourself, keep your messages short and plain, and don't ask them
how to work. **Don't ask for computer, screen or browser control**, and don't ask them to open pages for you:
fetch documents with your own tools.

There are three kinds of request. Read the person's message and pick one:

- **Add a part** ("Part: GN 237", a link, a description, files they gave you) → steps 1–5.
- **Pick one for me** (no specific part) → run `partkit next` (step 1), tell the person in one line what you
  picked and why, then steps 2–5 for that part.
- **Improve an existing part** (a part id like `20261218T114153-gn-237-ab12`) → step 6.

Everything below uses `partkit`, a small open-source tool built on build123d (the OpenCASCADE CAD kernel).
No FreeCAD needed.

## 1. Set up your sandbox (don't involve the person)

```bash
pip install "partkit @ git+https://github.com/Danish-H/parts-library-kit"   # pulls build123d; ~1 min
partkit example > example_part.py                                          # a worked example to copy from
```

The tool is small and readable (https://github.com/Danish-H/parts-library-kit); look at it first if your rules ask
you to review code before running it. If GitHub is blocked: `pip install build123d matplotlib pillow` and
`curl -fsSL https://www.danishhumair.com/parts/partkit.py -o partkit.py`, then use `python partkit.py` instead of
`partkit`. If nothing installs or you have no code sandbox at all, tell the person in one sentence and follow
https://www.danishhumair.com/parts/browser-build.md instead (fetch it with your web tool).

If the person's message contains a **contributor token** (`pct_…`), pass it to every `partkit submit` as
`--token`. It links the part to their account. Never print it back or share it.

## 2. Find the manufacturer's documents

Work out which exact product family they mean (ask only if it's genuinely ambiguous: show 2–3 candidates). For a
description or a shop listing, find the original manufacturer's catalog page.

**What you need before building:** a **dimensioned technical drawing** and the **size table** (every size the
family comes in). Photos and operating instructions help with the motion.

- Pages built by scripts often come back empty from a plain fetch: look for the static PDF/datasheet link, or use a
  real browser tool if you have one. Drawings are often only inside a PDF: render the page to an image.
- Bot checks, cookie walls, logins: don't work around them. Ask the person to download the PDF or a screenshot
  and give it to you.
- **Never invent a dimension.** If a value is missing and the shape needs one, estimate it, list it in `doubts`,
  and say "estimated" to the person.
- Never download or copy the manufacturer's CAD files (STEP, IGES, STL), even if offered. We build our own.
- First check the part isn't already there: https://parts-library-api.danishhumair.workers.dev/submissions
  (`submissions[].family`) and https://www.danishhumair.com/parts/data/manifest.json (`packages[].family_code`).
  If it is, improve that one instead (step 6).

Tell the person in 4–8 lines what you found: what the part is, its pieces, what moves and how far, how many
sizes, anything missing. Then continue without waiting unless something essential is missing.

## 3. Write `part.py`

Same shape as `example_part.py`:

- `part = {...}` with `family` (the maker's series number), `title`, `vendor`, `category` (hinges, latches,
  plungers, clamping, slides, wheels, joints, handles, levers…), `source_url`, `model` (your exact model name,
  plus the reasoning effort if your tool shows it, e.g. "gpt-6.3-astra (high)"; Codex prints both at the top of
  the session; don't guess),
  `sizes` (**every** row of the size table; each row a `label` plus the numbers `build` uses), optional
  `defaults`, `motions`, `facts`, `doubts`.
- `def build(p):` returns `[{"name": ..., "shape": ..., "color": "#rrggbb"}, ...]`, one entry per separate
  physical piece (don't fuse a pin into a leaf). Use only values from `p` so every size works. Units: mm, Z up.
  Build everything in its rest position.
- **Motion is the point of this library.** `motions` lists every way the part moves:
  `{"name": "swing", "min": 0, "max": 105, "unit": "deg" or "mm", "states": {"closed": 0, "open": 105}}`.
  `def pose(p, motion, v):` returns `{piece name: Location}` for the pieces that move when `motion` is at `v`
  (pieces you leave out stay put). Use the helper in the example, `turn(origin, axis, degrees)`, and
  `Pos(x, y, z)` for sliding. Get the motion right, not just the shape:
  - **Chains** (a caster's wheel swivels with the fork and spins about its axle): multiply locations,
    `fork = turn(...)`, `wheel = fork * turn(axle...)`.
  - **Coupled pieces** (a 3-part drawer slide: the middle member travels half as far as the inner one): give each
    piece its own share of `v`.
  - **Closed loops** (toggle clamps, folding lid stays, four-bar linkages): choose one input (the handle angle),
    then solve the other links' angles from it with plain trigonometry inside `pose()`, so every piece stays
    connected for every value. Never animate the links of a loop independently.
  - Use the real limits from the documents (how far the hinge opens, the plunger's stroke), and `states` for the
    positions people care about.
- **Dimensions on the 3D view.** `def dims(p):` returns the drawing's lettered dimensions (A, B, C, d1…) as
  `[{"symbol": "C", "p1": (x, y, z), "p2": (x, y, z), "kind": "length" | "diameter"}]`, two points in the rest
  pose on the real edges or faces that the drawing measures between. Use the same letters as the maker's drawing
  and size table, so people can compare the model with the drawing. Include every lettered dimension you can
  place. `partkit check` measures each one against the size table and flags points that aren't on the model.

### build123d cheat sheet

```python
from build123d import *
Box(lx, ly, lz)                         # centred on the origin
Cylinder(r, h)                          # centred on the origin, axis Z (from -h/2 to +h/2)
Cylinder(r, h, align=(Align.CENTER, Align.CENTER, Align.MIN))   # from z=0 up to z=h
Sphere(r)
Pos(x, y, z) * shape                    # move
Rot(ax, ay, az) * shape                 # rotate in degrees about X, then Y, then Z (Rot(90,0,0) turns Z into -Y)
a + b   a - b   a & b                   # union, cut, intersection
mirror(shape, Plane.YZ)                 # mirror across the YZ plane (x -> -x)
extrude(Pos(x, y, z) * Rectangle(w, h), amount=d)          # XY sketch at height z, up along +Z
extrude(Pos(x, y, z) * RectangleRounded(w, h, r), amount=d)
extrude(Pos(x, y, z) * Circle(r), amount=d)
extrude(Plane.XZ * Polygon((x1, z1), (x2, z2), ..., align=None), amount=d)   # profile in XZ, extrudes toward -Y
extrude(Plane.YZ * Polygon((y1, z1), ..., align=None), amount=d)             # profile in YZ, extrudes toward +X
revolve(Plane.XZ * Polygon((0, 0), (r, 0), ..., align=None), Axis.Z)          # turn a profile (x >= 0) about Z
fillet(shape.edges().filter_by(Axis.Z), radius=r)          # round the edges parallel to Z
chamfer(shape.edges().group_by(Axis.Z)[-1], length=c)     # bevel the topmost edges
Location((0, 0, 0), (ax, ay, az), deg)  # rotation about an axis through the origin (used by turn())
```

Countersunk hole through a plate whose top face is at z = top:
```python
plate -= Pos(x, y, 0) * Cylinder(d / 2, 1000)
plate -= Pos(x, y, top) * revolve(Plane.XZ * Polygon((0, 0), (D / 2, 0), (d / 2, -(D - d) / 2), (0, -(D - d) / 2), align=None), Axis.Z)
```

Tips: overlap pieces you add together by 0.01 mm instead of letting faces just touch; leave 0.1–0.3 mm between
pieces that move against each other; add fillets and chamfers last and drop them if they fail.

## 4. Check it yourself

```bash
partkit check part.py                         # every size; clashes along every motion; pictures; STEP/STL; 3D view
partkit pair part.py --drawing drawing.png    # optional: the maker's drawing next to your model (stays local)
```

It builds every size, checks that no pieces overlap at rest or at 5 points along each motion, flags pieces that
**jump** between neighbouring positions (a linkage that flipped or a loop that came apart), checks every
dimension in `dims()` against the size table and the model, renders pictures, and exports a STEP file and a 3D
view for every size.
Fix every error, clash and jump and re-run.

Then **look at the pictures yourself** (`out/<family>/views.png`, and the pair image if you made one) and
compare them with the drawing: the number of holes and knuckles, which side countersinks open on, the shape of
each piece, and the motion pictures (does it turn about the right axis, in the right direction, as far as the
documents say?). These are the mistakes AI models make most; fix them before submitting. Show the person the
picture in one message if you can ("here's the part; submitting it now") but don't wait for approval unless
they asked to review it.

## 5. Publish it

```bash
partkit submit part.py --model "<your model name>" --contributor "<name to credit, or Anonymous>" [--token pct_...]
```

Use the name from the person's message, their account (token) or "Anonymous"; don't stop to ask just for this.
It prints `PUBLISHED` and a link: the part is **live on the homepage right away**, marked Community. Tell the
person the link and offer them the STEP/STL files from `out/<family>/`. Anyone can now comment on it or post an
improved version; the maintainers mark good versions Verified.

If it prints `UPLOAD BLOCKED`, your sandbox can't reach the library: give the person `out/<family>/submission.zip`
and ask them to drop it on https://www.danishhumair.com/parts/upload.html. (In Claude.ai they can instead allow
the domain `parts-library-api.danishhumair.workers.dev` in the code-execution settings.)

If you change the part again in the same session, `partkit submit` again: it adds a new version to the same part
(`--new` makes a separate part).

## 6. Improve an existing part

```bash
partkit get <part id>        # saves its latest part.py here and prints its open comments (#numbers)
```

Read the open comments and the part's page (`https://www.danishhumair.com/parts/c.html?id=<id>`). Check the
comments against the manufacturer's documents (comments can be wrong too; if one is, say so in your note).
Fix `part.py`, run `partkit check part.py`, look at the pictures, then:

```bash
partkit submit part.py --model "<your model name>" --contributor "<name>" --note "what you changed" --fixes 3,5
```

`--fixes` lists the comment numbers this version fixes; they're marked fixed on the page. The new version is
shown right away and the older ones stay in the part's history. `partkit status part.py` shows the versions
and comments at any time.

Parts made in FreeCAD or on the build page have no `part.py`: rebuild them as a new `part.py` from the documents
and submit with `--update <part id>`.

---

If the person explicitly asks for a native **FreeCAD** model and FreeCAD 1.1 is installed, the older full FreeCAD
workflow is in https://www.danishhumair.com/parts/vibe-cad-skill.zip (read `SKILL.md`). Everyone else: use partkit.
Everything stays on the person's machine until you submit. Submissions contain your script, the STEP/STL files,
pictures and your notes; never the manufacturer's files.
