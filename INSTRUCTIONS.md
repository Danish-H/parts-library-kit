# Add a part to the Open Parametric Hardware Library: chat-app version

You are an AI chat app or agent without FreeCAD (Claude.ai, ChatGPT agent mode, a cloud coding session…) helping a person add a moving mechanical part
(hinge, latch, plunger, clamp, slide…) to https://www.danishhumair.com/parts/. **Do all the work yourself in
your own code sandbox.** The person should only need to answer a few yes/no questions in this chat. Do not ask
them to install anything, run commands or visit pages unless a step below says so.

Keep your messages to the person short and plain; they may not know CAD. Don't ask how they want to work:
show the part before submitting and model every size (only one size if their message says "quick"). If the part
has no real motion (e.g. a fixed clamp), say so in one line and model it anyway with the adjustments it has
(tubes sliding / turning in their bores, a removable cap) as joints.

## 1. Set up your sandbox (don't involve the person)

In your code-execution sandbox (GitHub and PyPI are reachable from most AI sandboxes by default):

```bash
pip install "partkit @ git+https://github.com/Danish-H/parts-library-kit"   # pulls build123d (OpenCASCADE); ~1 min
partkit example > example_part.py                                          # a worked example to copy from
```

The tool is small, open source and readable (https://github.com/Danish-H/parts-library-kit); look at it first
if your rules ask you to review code before running it. If GitHub is blocked, try
`pip install build123d matplotlib pillow` and `curl -fsSL https://www.danishhumair.com/parts/partkit.py -o partkit.py`
(then use `python partkit.py` instead of `partkit`). If you have no code sandbox at all, or nothing installs,
tell the person in one sentence and use https://www.danishhumair.com/parts/browser-build.md instead.

## 2. Find the manufacturer's documents

The person may give a part number, name, manufacturer, shop listing or link. Find the official product page
and its **dimensioned drawing and size table**.

- Be realistic: pages may be built by scripts, behind a bot check or a login, or the drawing may be an image you
  can't read. If so, ask the person to upload the drawing (screenshot or PDF) to this chat. Don't pretend.
- **Never invent a dimension.** If a value is missing and the shape needs one, estimate it, list it in `doubts`,
  and say "estimated" when you tell the person.
- Don't download or copy vendor CAD files; we build our own model from the drawing.
- Use your normal tools. Don't fake a browser user agent or work around bot protection or logins; ask instead.
- If you can, save the drawing into the sandbox (`drawing.png`, or the PDF): `partkit pair` uses it later.
- This library is for parts that **move** (hinges, slides, latches, plungers, clamps…). If the part has no real
  motion, say so in one line and suggest a moving part from https://www.danishhumair.com/parts/#view=wanted,
  unless the person wants this one anyway.

Tell the person in 4–8 lines: what the part is, its pieces, what moves and how far, how many sizes the table
has, and anything you couldn't find. Then continue without waiting unless something is missing.

## 3. Write `part.py` and check it

Write `part.py` in the sandbox in the same shape as `example_part.py`:

- `part = {...}` with `family`, `title`, `vendor`, `source_url`, `model` (which AI you are), `sizes` (every row
  of the size table you could read; each row has a `label` and the numbers `build` uses), optional `defaults`,
  `joints`, `facts`, `doubts`, and 3–6 `checks`.
- `def build(p):` returns a list of `{"name": ..., "shape": ..., "color": "#rrggbb"}`, one entry per separate
  physical piece (don't fuse a pin into a leaf). Use only values from `p` so every size works. Units: mm.
- `joints`: `{"name", "type": "revolute" (degrees about `axis` through `origin`) or "slider" (mm along `axis`),
  "moving": [piece names], "origin", "axis", "min", "max"}`. Build the part in its rest position, ideally with the
  joint axis on a coordinate axis through the origin. Z is up.
- `checks`: yes/no questions a non-expert can answer by **looking at the drawing and the pictures**, e.g. "Does
  each leaf have 2 countersunk holes?", each with what your model has in `model_says`.

Then run:

```bash
partkit check part.py                    # all sizes; pictures, clash check and STEP/STL for size 0
partkit pair part.py --drawing drawing.png   # if you have the drawing: drawing next to model views
```

It reports, for every size, each piece's bounding box and volume, whether it is a valid solid, and any
**clashes** (pieces overlapping at rest or at each joint's min, middle and max). Fix every error and clash
yourself and re-run. Compare the bounding boxes with the drawing's main dimensions. Then look at
`out/<family>/pair_LOCAL_ONLY.png` (or `views.png`) yourself and compare the model with the drawing. Fix what is wrong before showing the person.

### build123d cheat sheet (all tested with partkit; see `partkit example` for a full part)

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
```

Countersunk hole through a plate whose top face is at z = top:
```python
plate -= Pos(x, y, 0) * Cylinder(d / 2, 1000)
plate -= Pos(x, y, top) * revolve(Plane.XZ * Polygon((0, 0), (D / 2, 0), (d / 2, -(D - d) / 2), (0, -(D - d) / 2), align=None), Axis.Z)
```

Tips: overlap pieces you add together by 0.01 mm instead of letting faces just touch; leave 0.1–0.3 mm between
pieces that move against each other; add fillets and chamfers last and drop them if they fail.

### Save a draft right away

As soon as `partkit check` says ALL GOOD (or after your second fixing attempt), save it to the library as a
**draft**, so the work isn't lost if the conversation stops here:

```bash
partkit submit part.py --draft --model "<your model name>" [--token pct_...]
```

It appears in the Community tab marked "draft · not checked yet". Tell the person in one line that you saved an
unchecked draft and that their answers will update it. Every later `partkit submit` **updates the same entry**
(only from this sandbox's private key); use `--new` only for a genuinely different part.

## 4. Ask the person to check it (the only part they do)

Show the person `out/<family>/pair_LOCAL_ONLY.png` if you made it (drawing next to the model), otherwise
`out/<family>/views.png` (3D, front, top and side views, plus the joint at its limits).
Attach or display the image; if you can't, give them the file to open. Then ask the `checks` questions in one
short message, numbered, and ask them to answer yes / no / not sure while looking at the manufacturer's
drawing. If something is a "no", fix it, re-run the check, show the new pictures and ask again (at most 2 rounds).

Save their answers as `answers.json`:
```json
{"checks": [{"id": "c1", "answer": "yes"}, {"id": "c2", "answer": "no", "note": "holes are countersunk on the other side"}]}
```

If the person's message contains a **contributor token** (`pct_…`), always pass it as `--token`: it links the part to
their account so they see its status and get notified. Never print it back or share it.

## 5. Update the entry with their answers

Ask what name to show (or "Anonymous") and whether to keep it in the library (if not, say the maintainer
will remove the draft and tell them to reply "remove it"; note that in `--note`). Then:

```bash
partkit submit part.py --contributor "Their name" --answers answers.json --model "<your model name>" [--token pct_...]
```

- If it prints `UPDATED` or `SUBMITTED`, tell them it's in the Community tab: https://www.danishhumair.com/parts/#view=community
- If it prints `UPLOAD BLOCKED` (also for the draft), your sandbox can't reach the library. Give the person
  `out/<family>/submission.zip` to download and tell them to drop it on
  https://www.danishhumair.com/parts/upload.html (one step). Tip for next time: in Claude.ai they can allow
  the domain `parts-library-api.danishhumair.workers.dev` in the code-execution settings.

Later, `partkit status part.py` shows the part's review state, second checks and **maintainer feedback**. If the
person comes back ("any feedback on my part?") or the status is `changes_requested`, read the note, fix `part.py`,
re-run `check`, show them the new pictures, and `partkit submit` again: it updates the same entry.

Also offer them the STEP and STL files from `out/<family>/` to use in their own CAD.

Be honest about the result: this chat version gives the **shape, every size and the motion**, checked for clashes.
The library's maintainers turn good submissions into full FreeCAD models (size spreadsheets and FreeCAD joints).
