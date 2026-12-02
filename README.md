# partkit

Build, check and submit **moving mechanical parts** (hinges, slides, latches, plungers, clamps…) for the
[Open Parametric Hardware Library](https://www.danishhumair.com/parts), from any AI sandbox. FreeCAD isn't needed:
it uses [build123d](https://github.com/gumyr/build123d), which runs on the OpenCASCADE kernel.

```bash
pip install "partkit @ git+https://github.com/Danish-H/parts-library-kit"
partkit example > part.py       # a worked example: `part` dict (sizes, joints, checks) + build(p)
partkit check part.py           # build every size, check pieces are valid and don't clash, export STEP/STL, render views
partkit pair part.py --drawing drawing.png   # drawing next to model views, for checking (stays local)
partkit submit part.py --contributor "Name" --answers answers.json
```

**AI agents:** follow [INSTRUCTIONS.md](INSTRUCTIONS.md) (same as https://www.danishhumair.com/parts/chat.md).

What gets submitted: your part script, the STEP/STL files, model-only pictures, the check report and the
contributor's yes/no answers. Vendor drawings, PDFs and the drawing/model pair image are never uploaded.

MIT licence.
