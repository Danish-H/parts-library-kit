#!/usr/bin/env python3
"""partkit: build, check, picture and submit a library part from an AI agent's own sandbox.

No FreeCAD needed: uses build123d (the OpenCASCADE kernel, `pip install build123d matplotlib`).
Instructions for the AI: https://www.danishhumair.com/parts/chat.md

  partkit example > part.py                  # a worked example to start from
  partkit next                               # a part nobody has modelled yet (when the person has none in mind)
  partkit get <id>                           # download an existing part to improve it, with its open comments
  partkit check part.py                      # build every size, check clashes along every motion, export STEP/STL/3D view
  partkit check part.py --size 2             # pictures for size index 2 (default: the first size)
  partkit pair part.py --drawing drawing.png # vendor drawing next to the model views (local only, never uploaded)
  partkit submit part.py --model "AI name" [--contributor "Name"] [--note "what changed"] [--fixes 3,5] [--token pct_...]
  partkit status part.py                     # the part's versions and comments
  partkit comment gn-810 "what is wrong"     # report a problem with a library part you used
  partkit core [gn-237 --size 40 --holes]    # core-library parts as real STEP geometry + joints, every catalogue size

(`python partkit.py ...` works the same if you only have this file.)

part.py defines a dict `part` (family, sizes, motions, ...), `def build(p)` that returns a list of
{"name": str, "shape": build123d shape, "color": "#rrggbb" (optional)} and, for anything that moves,
`def pose(p, motion, v)` that returns {piece name: build123d Location} for motion `motion` at value `v`
(pieces not listed stay where build() put them). p = defaults merged with one size row.
Older scripts with `joints` (one revolute/slider joint each) still work.
Everything is written to ./out/<family>/.
"""
import argparse, importlib.util, io, json, math, os, struct, sys, traceback, urllib.request, zipfile
from datetime import datetime, timezone
from pathlib import Path

API = "https://parts-library-api.danishhumair.workers.dev"
UA = {"User-Agent": "partkit/0.5 (+https://www.danishhumair.com/parts)"}
PAL = ["#7d93ad", "#c99a62", "#9aa0a6", "#7fa383", "#b38ab3", "#c4b86a", "#73b3b8", "#cc7a7a"]


def load(path):
    spec = importlib.util.spec_from_file_location("part_script", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    if not hasattr(m, "part") or not hasattr(m, "build"):
        sys.exit("part.py must define `part = {...}` and `def build(p):`")
    return m


def params(part, i):
    sizes = part.get("sizes") or [{}]
    return {**part.get("defaults", {}), **sizes[i]}


def run_build(m, i):
    out = m.build(params(m.part, i))
    if not isinstance(out, (list, tuple)):
        out = [{"name": "part", "shape": out}]
    items = []
    for k, o in enumerate(out):
        if not isinstance(o, dict) or o.get("shape") is None:
            raise ValueError(f"build() item {k + 1} must be a dict with a 'shape'")
        items.append({"name": str(o.get("name") or f"part{k + 1}"), "shape": o["shape"], "color": o.get("color") or PAL[k % len(PAL)]})
    return items


def bbox(s):
    b = s.bounding_box()
    return [round(b.min.X, 3), round(b.min.Y, 3), round(b.min.Z, 3)], [round(b.max.X, 3), round(b.max.Y, 3), round(b.max.Z, 3)]


def valid(s):
    v = getattr(s, "is_valid", True)
    return bool(v() if callable(v) else v)


def turn(origin, axis, deg):
    """Location that rotates by `deg` degrees about the axis through `origin` with direction `axis`."""
    from build123d import Location
    from OCP.gp import gp_Trsf, gp_Ax1, gp_Pnt, gp_Dir
    t = gp_Trsf(); t.SetRotation(gp_Ax1(gp_Pnt(*map(float, origin)), gp_Dir(*map(float, axis))), math.radians(float(deg)))
    return Location(t)


def slide(direction, mm):
    """Location that moves by `mm` along `direction`."""
    from build123d import Location
    n = math.sqrt(sum(float(x) ** 2 for x in direction)) or 1
    return Location(tuple(float(x) / n * float(mm) for x in direction))


def motions_of(m, part):
    """[(motion dict, pose function(p, v) -> {piece: Location})] from `motions` + pose(), or from legacy `joints`."""
    out = []
    if part.get("motions") and hasattr(m, "pose"):
        for mo in part["motions"]:
            out.append((mo, (lambda mo: lambda p, v: m.pose(p, mo["name"], v) or {})(mo)))
        return out
    for j in part.get("joints", []):
        lin = j.get("type") in ("slider", "prismatic")
        mo = {"name": j.get("name", "joint"), "min": j.get("min", 0), "max": j.get("max", 0), "unit": "mm" if lin else "deg", "type": j.get("type", "revolute")}
        def f(p, v, j=j, lin=lin):
            loc = slide(j.get("axis", [0, 0, 1]), v) if lin else turn(j.get("origin", [0, 0, 0]), j.get("axis", [0, 0, 1]), v)
            return {n: loc for n in j.get("moving", [])}
        out.append((mo, f))
    return out


def posed(items, locs):
    return [{**it, "shape": it["shape"].moved(locs[it["name"]]) if it["name"] in locs else it["shape"]} for it in items]


def samples(mo, n):
    lo, hi = float(mo.get("min", 0)), float(mo.get("max", 0))
    return [lo + (hi - lo) * k / (n - 1) for k in range(n)] if n > 1 else [lo]


def loc_matrix(loc):
    t = loc.wrapped.Transformation()
    return [round(t.Value(r, c), 6) for r in (1, 2, 3) for c in (1, 2, 3, 4)]


def overlap(a, b):
    try:
        ba, bb = a.bounding_box(), b.bounding_box()      # cheap reject first: most pairs are nowhere near each other
        if ba.min.X > bb.max.X or bb.min.X > ba.max.X or ba.min.Y > bb.max.Y or bb.min.Y > ba.max.Y or ba.min.Z > bb.max.Z or bb.min.Z > ba.max.Z:
            return 0.0
    except Exception:
        pass
    try:
        x = a & b
        return float(getattr(x, "volume", 0) or 0)
    except Exception:
        return 0.0


def clashes(items, mos, p, tol):
    """Pairwise overlap volumes at rest and at 5 points along every motion (min, 25%, middle, 75%, max).
    Overlaps that already exist at rest (press fits, threads) are reported once at rest, not again for every pose."""
    found, rest = [], {}
    def pairs(its, label, locs=None):
        for x in range(len(its)):
            for y in range(x + 1, len(its)):
                if locs is not None:   # same placement as at rest relative to each other -> same overlap as at rest
                    a, b = locs.get(its[x]["name"]), locs.get(its[y]["name"])
                    if (a is None and b is None) or (a is not None and b is not None and loc_matrix(a) == loc_matrix(b)):
                        continue
                vol = overlap(its[x]["shape"], its[y]["shape"])
                key = (its[x]["name"], its[y]["name"])
                if label == "rest":
                    rest[key] = vol
                    if vol > tol:
                        found.append({"pose": "rest", "parts": list(key), "overlap_mm3": round(vol, 3)})
                elif vol - rest.get(key, 0) > tol:
                    found.append({"pose": label, "parts": list(key), "overlap_mm3": round(vol, 3)})
    pairs(items, "rest")
    for mo, f in mos:
        for v in samples(mo, 5):
            locs = f(p, v)
            if locs:
                pairs(posed(items, locs), f"{mo.get('name', 'motion')}={v:g}", locs)
    return found


def jumps(items, mos, p):
    """A piece that leaps between two neighbouring frames usually means a linkage solution flipped or a loop opened."""
    out = []
    from build123d import Vector
    for mo, f in mos:
        vs = samples(mo, 25)
        poses = {v: f(p, v) for v in vs}
        for it in items:
            c = it["shape"].bounding_box().center()
            pts = []
            for v in vs:
                loc = poses[v].get(it["name"])
                if loc is None: pts.append(c); continue
                m = loc_matrix(loc)   # move the centre point with the pose matrix (no geometry work)
                pts.append(Vector(m[0] * c.X + m[1] * c.Y + m[2] * c.Z + m[3], m[4] * c.X + m[5] * c.Y + m[6] * c.Z + m[7], m[8] * c.X + m[9] * c.Y + m[10] * c.Z + m[11]))
            steps = [(pts[k + 1] - pts[k]).length for k in range(len(pts) - 1)]
            nz = sorted(x for x in steps if x > 1e-6)
            if len(nz) >= 4:
                med = nz[len(nz) // 2]
                big = [k for k, x in enumerate(steps) if x > max(1.0, 6 * med)]
                if big:
                    k = big[0]
                    out.append({"motion": mo.get("name"), "piece": it["name"], "between": [round(vs[k], 3), round(vs[k + 1], 3)], "jump_mm": round(steps[k], 2)})
    return out


def explode_steps(m, p, items):
    """Assemblies: explode(p) -> ordered assembly steps [{title, parts:[names], dir:(x,y,z), dist}]. Step 1 goes on first."""
    from build123d import Location, Vector
    if not hasattr(m, "explode"):
        return []
    names = {it["name"] for it in items}
    out = []
    for k, st in enumerate(m.explode(p) or []):
        d = Vector(*st.get("dir", (0, 0, 1)))
        if d.length < 1e-9: raise ValueError(f"explode step {k + 1}: dir is zero")
        miss = [n for n in st.get("parts", []) if n not in names]
        if miss: raise ValueError(f"explode step {k + 1}: unknown pieces {miss} (build() names: {sorted(names)})")
        on = st.get("on")
        if on is not None and not (isinstance(on, int) and 1 <= on <= k):
            raise ValueError(f"explode step {k + 1}: 'on' must be the number of an earlier step (1..{k})")
        out.append({"title": str(st.get("title") or f"Step {k + 1}"), "note": str(st.get("note") or ""), "parts": list(st.get("parts", [])),
                    "dir": tuple(d.normalized()), "dist": float(st.get("dist", 50)), "on": on})
    return out


def explode_locs(steps, u):
    """Piece -> Location at explode amount u in [0, 1]: the last step leaves first, then the one before it, and so on."""
    from build123d import Location, Vector
    n, out, off = len(steps), {}, []
    for k, st in enumerate(steps):
        f = min(1.0, max(0.0, u * n - (n - 1 - k)))
        v = [c * st["dist"] * f for c in st["dir"]]
        if st.get("on"):   # rides on an earlier step (screws on the rail they hold): add that step's offset
            v = [a + b for a, b in zip(v, off[st["on"] - 1])]
        off.append(v)
        if any(abs(c) > 1e-9 for c in v):
            for name in st["parts"]:
                out[name] = Location(tuple(v))
    return out


def explode_clashes(items, steps, tol):
    """Take the assembly apart in reverse order; each step's pieces must slide out without passing through the pieces
    still in place (the ground pieces and every earlier step)."""
    from build123d import Location, Vector
    found, by = [], {it["name"]: it for it in items}
    for k in range(len(steps) - 1, -1, -1):
        st = steps[k]
        later = {n for s2 in steps[k:] for n in s2["parts"]}
        still = [it for it in items if it["name"] not in later]
        moving = [by[n] for n in st["parts"]]
        rest = {(a["name"], b["name"]): overlap(a["shape"], b["shape"]) for a in moving for b in still}
        for f in (0.25, 0.5, 0.75, 1.0):
            loc = Location(tuple(c * st["dist"] * f for c in st["dir"]))
            for a in moving:
                sa = a["shape"].moved(loc)
                for b in still:
                    vol = overlap(sa, b["shape"])
                    if vol - rest[(a["name"], b["name"])] > tol:
                        found.append({"step": k + 1, "title": st["title"], "at": f, "parts": [a["name"], b["name"]], "overlap_mm3": round(vol, 3)})
                        break
    # fully exploded: nothing may overlap (a later step must go further than an earlier one in the same direction)
    if steps:
        locs = explode_locs(steps, 1.0)
        ex = [{**it, "shape": it["shape"].moved(locs[it["name"]]) if it["name"] in locs else it["shape"]} for it in items]
        for x in range(len(ex)):
            for y in range(x + 1, len(ex)):
                if ex[x]["name"] in locs or ex[y]["name"] in locs:
                    vol = overlap(ex[x]["shape"], ex[y]["shape"]) - overlap(items[x]["shape"], items[y]["shape"])
                    if vol > tol:
                        found.append({"step": 0, "title": "fully exploded view", "at": 1.0, "parts": [ex[x]["name"], ex[y]["name"]], "overlap_mm3": round(vol, 3)})
    # one report per step/pair is enough
    seen, uniq = set(), []
    for c in found:
        key = (c["step"], tuple(c["parts"]))
        if key not in seen: seen.add(key); uniq.append(c)
    return uniq


_TESS = {}
def tess(shape, tol, ang=0.5):
    """(V, T) numpy arrays for a shape, computed once per shape and tolerance (OCC triangulation is the slow part,
    especially for parts made of many faces). Poses move the vertices with a matrix instead of re-triangulating."""
    import numpy as np
    key = (id(shape), round(tol, 6), ang)
    hit = _TESS.get(key)
    if hit is None:
        verts, tris = shape.tessellate(tol, ang)
        hit = (shape, np.array([[v.X, v.Y, v.Z] for v in verts], dtype=float).reshape(-1, 3), np.array(tris, dtype=np.int64).reshape(-1, 3))
        _TESS[key] = hit          # keeps `shape` alive so its id isn't reused
    return hit[1], hit[2]


def moved_verts(V, loc):
    import numpy as np
    if loc is None or not len(V): return V
    m = np.array(loc_matrix(loc)).reshape(3, 4)
    return V @ m[:, :3].T + m[:, 3]


def mesh_tol(items, budget):
    """Tessellation tolerance that keeps the viewer mesh near `budget` bytes (fine threads/springs explode otherwise)."""
    lo = [min(bbox(it["shape"])[0][k] for it in items) for k in range(3)]; hi = [max(bbox(it["shape"])[1][k] for it in items) for k in range(3)]
    diag = math.dist(lo, hi) or 1.0
    return max(0.02, diag * (0.0015 if budget > 3_000_000 else 0.004))


def dims_of(m, p, items=None):
    """Catalog dimensions drawn in the 3D view, from optional `def dims(p)` in part.py:
    [{"symbol": "C", "p1": (x, y, z), "p2": (x, y, z), "kind": "length" | "diameter" | "radius", "value": optional}]
    Each is measured (|p2 - p1|) and compared with the size table value p[symbol] (or "value")."""
    if not hasattr(m, "dims"): return []
    out = []
    for it in (m.dims(p) or []):
        try:
            p1 = [float(x) for x in it["p1"]]; p2 = [float(x) for x in it["p2"]]
        except Exception:
            continue
        sym = str(it.get("symbol", "?")); kind = it.get("kind", "length")
        want = it.get("value", p.get(sym))
        meas = math.dist(p1, p2) * (2 if kind == "radius" and it.get("as_diameter") else 1)
        row = {"symbol": sym, "kind": kind, "p1": p1, "p2": p2, "measured": round(meas, 3)}
        if isinstance(want, (int, float)) and not isinstance(want, bool):
            row["table_value"] = round(float(want), 3)
            row["status"] = "ok" if abs(meas - want) <= max(0.05, 0.01 * abs(want)) else "mismatch"
        if items:   # both points must sit on the model, otherwise the line proves nothing about the geometry
            from build123d import Vector
            tol = max(0.1, 0.005 * meas)
            def off_by(q):   # 0 if on or inside a piece (OpenCASCADE measures an inside point to the nearest face)
                v = Vector(*q)
                for i in items:
                    try:
                        if i["shape"].is_inside(v, tol / 2): return 0.0
                    except Exception:
                        pass
                return min(float(i["shape"].distance_to(v)) for i in items)
            off = [off_by(q) for q in (p1, p2)]
            row["off_surface_mm"] = [round(x, 3) for x in off]
            if max(off) > tol:
                row["status"] = "off part"
        out.append(row)
    return out


def export_viewer(items, mos, p, d, budget=4_000_000, stem="viewer", dims=None, steps=None):
    """Meshes + pre-computed motion frames in the website's 3D viewer format (<stem>.json + <stem>.bin).
    Coarsens the mesh until the binary is under `budget` bytes."""
    tol = mesh_tol(items, budget)
    for _ in range(5):
        n = _export_viewer(items, mos, p, d, tol, stem, dims or [], steps or [])
        if n <= budget: return n
        tol *= 2
    return n


def _export_viewer(items, mos, p, d, tol, stem, dims, steps=()):
    pos, idx, parts = [], [], []
    for it in items:
        V, T = tess(it["shape"], tol, 0.5)
        v0, i0 = len(pos), len(idx)
        pos += V.tolist()
        idx += (T + 0).ravel().tolist()
        parts.append({"name": it["name"], "label": it["name"], "color": it.get("color"), "v0": v0, "nv": len(V), "i0": i0, "ni": len(idx) - i0, "pose": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]})
    eye = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]
    motions, moving = [], set()
    for mo, f in mos:
        frames = []
        for v in samples(mo, 37):
            locs = f(p, v); moving |= set(locs)
            frames.append({"v": round(v, 4), "p": [loc_matrix(locs[it["name"]]) if it["name"] in locs else eye for it in items]})
        lin = mo.get("unit") == "mm"
        motions.append({"joint": mo.get("name"), "label": mo.get("name"), "type": "Slider" if lin else "Revolute", "unit": "mm" if lin else "deg",
                        "lo": float(mo.get("min", 0)), "hi": float(mo.get("max", 0)), "states": mo.get("states", {}), "method": "solved", "frames": frames})
    mj = {"kind": "model", "src": "partkit", "parts": parts, "nv": len(pos), "ni": len(idx), "mesh": stem + ".bin", "joints": [],
          "motions": motions, "grounded": [it["name"] for it in items if it["name"] not in moving], "warnings": [], "dims": dims}
    if steps:   # assemblies: an "explode" pseudo-motion (0 = assembled, 1 = fully apart, steps leave in reverse order) + the steps
        nf = min(97, 8 * len(steps) + 1)
        fr = []
        for k in range(nf):
            u = k / (nf - 1); locs = explode_locs(steps, u)
            fr.append({"v": round(u, 5), "p": [loc_matrix(locs[it["name"]]) if it["name"] in locs else eye for it in items]})
        mj["explode"] = {"steps": [{"title": s["title"], "note": s["note"], "parts": s["parts"]} for s in steps],
                         "motion": {"joint": "explode", "label": "explode", "type": "Slider", "unit": "", "lo": 0, "hi": 1, "states": {}, "method": "solved", "frames": fr}}
    with open(d / (stem + ".bin"), "wb") as fh:
        fh.write(struct.pack(f"<{len(pos) * 3}f", *[c for v in pos for c in v]))
        fh.write(struct.pack(f"<{len(idx)}I", *idx))
    (d / (stem + ".json")).write_text(json.dumps(mj, separators=(",", ":")))
    return (d / (stem + ".bin")).stat().st_size


def render(items, path, view, title, pose=None, transparent=False):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection
    import numpy as np
    from matplotlib.colors import to_rgb
    views = {"iso": (24, -58), "front": (0, -90), "top": (90, -90), "right": (0, 0)}
    elev, azim = views[view]
    fig = plt.figure(figsize=(5, 5), dpi=130)
    ax = fig.add_subplot(111, projection="3d")
    ax.set_proj_type("ortho")
    lo, hi = np.array([1e9] * 3), np.array([-1e9] * 3)
    light = np.array([0.4, -0.6, 0.7]); light /= np.linalg.norm(light)
    tol = mesh_tol(items, 4_000_001) * 0.6          # ~0.1% of the model's size: plenty for a 650 px picture
    for it in items:
        V, T = tess(it["shape"], tol, 0.4)
        V = moved_verts(V, (pose or {}).get(it["name"]))
        if not len(T):
            continue
        P = V[T]
        n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]); n /= (np.linalg.norm(n, axis=1, keepdims=True) + 1e-12)
        shade = 0.45 + 0.55 * np.abs(n @ light)
        base = np.array(to_rgb(it["color"]))
        fc = np.clip(base[None] * shade[:, None], 0, 1)
        ax.add_collection3d(Poly3DCollection(P, facecolors=fc, edgecolors=fc, linewidths=0.25))
        lo, hi = np.minimum(lo, V.min(0)), np.maximum(hi, V.max(0))
    c, r = (lo + hi) / 2, (hi - lo).max() / 2 * 1.05
    ax.set_xlim(c[0] - r, c[0] + r); ax.set_ylim(c[1] - r, c[1] + r); ax.set_zlim(c[2] - r, c[2] + r)
    ax.set_box_aspect((1, 1, 1)); ax.view_init(elev=elev, azim=azim); ax.set_axis_off()
    if transparent:  # library thumbnail: no title, no background, so it sits on the site's own view colour
        fig.patch.set_alpha(0); ax.patch.set_alpha(0)
        fig.savefig(path, bbox_inches="tight", pad_inches=0.02, transparent=True); plt.close(fig); return
    ax.set_title(title, fontsize=9)
    fig.savefig(path, bbox_inches="tight", facecolor="white"); plt.close(fig)


def write_stl(items, path, tol):
    """Binary STL of all pieces from the cached triangulation (build123d's export_stl re-triangulates very finely)."""
    import numpy as np
    chunks = []
    for it in items:
        V, T = tess(it["shape"], tol, 0.5)
        if len(T): chunks.append(V[T])
    P = np.concatenate(chunks) if chunks else np.zeros((0, 3, 3))
    n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]); n /= (np.linalg.norm(n, axis=1, keepdims=True) + 1e-12)
    rec = np.zeros(len(P), dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]); rec["n"] = n; rec["v"] = P
    with open(path, "wb") as fh:
        fh.write(b"partkit STL".ljust(80, b" ")); fh.write(np.uint32(len(P)).tobytes()); fh.write(rec.tobytes())


def contact_sheet(paths, out):
    from PIL import Image
    ims = [Image.open(p).convert("RGB") for p in paths]
    w = max(i.width for i in ims); h = max(i.height for i in ims)
    cols = 3; rows = math.ceil(len(ims) / cols)
    sheet = Image.new("RGB", (cols * w, rows * h), "white")
    for k, im in enumerate(ims):
        sheet.paste(im, ((k % cols) * w, (k // cols) * h))
    sheet.save(out)


def contributor_key():
    """Private key kept in ~/.parts-library/contributor.json: links this person's submissions and lets them update them."""
    import secrets
    f = Path(os.environ.get("PARTS_LIBRARY_KEY_FILE", Path.home() / ".parts-library" / "contributor.json"))
    try:
        k = json.loads(f.read_text()).get("key")
        if k:
            return k
    except Exception:
        pass
    k = "plk_" + secrets.token_urlsafe(32)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"key": k, "created": datetime.now(timezone.utc).isoformat(), "about": "Private key for danishhumair.com/parts. Keep it; don't share it."}))
    try:
        os.chmod(f, 0o600)
    except Exception:
        pass
    return k


def outdir(part):
    d = Path("out") / "".join(c if c.isalnum() or c in "-_." else "_" for c in str(part.get("family", "part")))
    d.mkdir(parents=True, exist_ok=True)
    return d


def cmd_check(a):
    m = load(a.script); part = m.part; d = outdir(part)
    sizes = part.get("sizes") or [{}]
    mos = motions_of(m, part)
    report = {"family": part.get("family"), "sizes": [], "ok": True, "motions": [mo for mo, _ in mos]}
    is_asm = part.get("kind") == "assembly"
    if is_asm and not hasattr(m, "explode"):
        print("NOTE: no explode(p) defined. Add it so the website can show the exploded view and step-by-step instructions (see assemble.md).")
    if not hasattr(m, "dims") and not is_asm:
        print("NOTE: no dims(p) defined. Add it so the website can draw the catalog dimensions (A, B, C...) on the 3D view and we can check them (see `partkit example`).")
    if not mos:
        print("NOTE: no motions defined. This library is for moving parts: add `motions` + `def pose(p, motion, v)` (see `partkit example`).")
    for i in range(len(sizes)):
        row = {"index": i, "label": sizes[i].get("label", f"size {i + 1}")}
        try:
            p = params(part, i)
            items = run_build(m, i)
            row["parts"] = {it["name"]: {"bbox_min": bbox(it["shape"])[0], "bbox_max": bbox(it["shape"])[1],
                                         "volume_mm3": round(float(it["shape"].volume), 2), "valid": valid(it["shape"])} for it in items}
            full = i == a.size or a.all_clash
            row["clashes"] = clashes(items, mos, p, a.tol) if full else "not checked (use --all-clash)"
            row["jumps"] = jumps(items, mos, p) if full else []
            row["dims"] = dims_of(m, p, items if full else None)
            if hasattr(m, "explode") and full:
                st = explode_steps(m, p, items)
                row["explode_steps"] = len(st)
                row["explode_clashes"] = explode_clashes(items, st, a.tol)
                if row["explode_clashes"]: report["ok"] = False
            bad = [q for q in row["dims"] if q.get("status") in ("mismatch", "off part")]
            if bad: report["ok"] = False
            if any(not q["valid"] or q["volume_mm3"] <= 0 for q in row["parts"].values()) or (isinstance(row["clashes"], list) and row["clashes"]) or row["jumps"]:
                report["ok"] = False
        except Exception as e:
            row["error"] = f"{type(e).__name__}: {e}"; row["trace"] = traceback.format_exc().splitlines()[-4:]; report["ok"] = False
        report["sizes"].append(row)
        print(f"[{i}] {row['label']}: " + ("ERROR " + row["error"] if "error" in row else
              f"{len(row['parts'])} pieces, clashes: {row['clashes'] if isinstance(row['clashes'], str) else len(row['clashes'])}"
              + (f", JUMPS: {len(row['jumps'])}" if row.get("jumps") else "")))
        for c in row.get("clashes") or [] if isinstance(row.get("clashes"), list) else []:
            print(f"     clash at {c['pose']}: {c['parts'][0]} / {c['parts'][1]} overlap {c['overlap_mm3']} mm3")
        for q in row.get("dims") or []:
            if q.get("status") == "mismatch":
                print(f"     dimension {q['symbol']}: measured {q['measured']} but the size table says {q['table_value']} (points in dims() or the geometry are off)")
            elif q.get("status") == "off part":
                print(f"     dimension {q['symbol']}: its end points are {q['off_surface_mm']} mm away from the model; put them on the real edges/faces it measures")
        for c in row.get("explode_clashes") or []:
            print(f"     explode step {c['step']} ('{c['title']}'): {c['parts'][0]} passes through {c['parts'][1]} at {int(c['at'] * 100)}% of its way out. "
                  "Change its dir/dist or the step order (later steps come out first).")
        for j in row.get("jumps") or []:
            print(f"     jump in '{j['motion']}': {j['piece']} moves {j['jump_mm']} mm between {j['between'][0]} and {j['between'][1]} (linkage flipped or loop opened?)")
    # pictures + exports for the chosen size
    i = a.size
    p = params(part, i)
    items = run_build(m, i)
    label = sizes[i].get("label", "")
    pics = []
    for v in ("iso", "front", "top", "right"):
        q = d / f"{v}.png"; render(items, q, v, f"{part.get('family', '')} {label} · {v}"); pics.append(q)
    render(items, d / "thumb.png", "iso", "", transparent=True)
    for mo, f in mos[:3]:
        lo, hi = float(mo.get("min", 0)), float(mo.get("max", 0))
        for v in ((lo, hi) if len(mos) > 1 else (lo, (lo + hi) / 2, hi)):
            q = d / f"motion_{mo.get('name', 'm')}_{v:g}.png"
            render(items, q, "iso", f"{mo.get('name', 'motion')} at {v:g}{' mm' if mo.get('unit') == 'mm' else '°'}", pose=f(p, v)); pics.append(q)
    contact_sheet(pics, d / "views.png")
    from build123d import Compound, export_step, export_stl
    comp = Compound(children=[it["shape"] for it in items])
    export_step(comp, str(d / "model.step")); write_stl(items, d / "model.stl", mesh_tol(items, 4_000_001))
    try:
        nb = export_viewer(items, mos, p, d, dims=dims_of(m, p, items), steps=explode_steps(m, p, items))
        report["viewer_bytes"] = nb
    except Exception as e:
        print(f"(3D viewer export skipped: {e})")
    # every size: its own STEP and a lighter 3D view, so the website can offer a size picker
    sd = d / "sizes"
    if not a.no_sizes and len(sizes) > 1:
        import shutil
        shutil.rmtree(sd, ignore_errors=True)
        for k in range(len(sizes)):
            try:
                kd = sd / str(k); kd.mkdir(parents=True, exist_ok=True)
                its = run_build(m, k); pk = params(part, k)
                export_step(Compound(children=[it["shape"] for it in its]), str(kd / "model.step"))
                export_viewer(its, mos, pk, kd, budget=1_500_000, dims=dims_of(m, pk))
            except Exception as e:
                print(f"(size {k} export skipped: {e})")
        print(f"Exported STEP + 3D view for all {len(sizes)} sizes to {sd}")
    report["pictures"] = [str(q) for q in pics]; report["picture_sheet"] = str(d / "views.png")
    (d / "report.json").write_text(json.dumps(report, indent=1))
    print(f"\n{'ALL GOOD' if report['ok'] else 'PROBLEMS FOUND'}: report {d / 'report.json'}")
    print(f"Look at: {d / 'views.png'} (also iso/front/top/right and motion pictures in {d})")
    print(f"Files: {d / 'model.step'}, {d / 'model.stl'}, 3D view: {d / 'viewer.json'}")


def api(path, data=None):
    req = urllib.request.Request(API + path, data=json.dumps(data).encode() if data is not None else None, method="POST" if data is not None else "GET",
                                 headers={**UA, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def state_file(part):
    return outdir(part) / "submission.json"


def cmd_submit(a):
    m = load(a.script); part = m.part; d = outdir(part)
    if not (d / "report.json").exists():
        sys.exit("Run `check` first.")
    rep = json.loads((d / "report.json").read_text())
    mos = [mo for mo, _ in motions_of(m, part)]
    fam = {"family": str(part.get("family", "Unnamed part")), "title": part.get("title", ""), "vendor": part.get("vendor", ""), "category": part.get("category", ""),
           "source_url": part.get("source_url", ""), "units": "mm", "sizes": part.get("sizes", []), "joints": part.get("joints", []), "motions": mos,
           "components": part.get("facts", {}).get("components", ""), "states_and_motion": part.get("facts", {}).get("motion", ""),
           "mounting": part.get("facts", {}).get("mounting", ""), "doubts": part.get("doubts", []), "build": "build123d / OpenCASCADE (partkit)",
           "kind": part.get("kind", "part"), "why": part.get("why", ""), "bom": part.get("bom", [])}
    fixes = [int(x) for x in str(a.fixes or "").replace("#", "").split(",") if x.strip().isdigit()]
    meta = {"family": fam["family"], "contributor": a.contributor, "model": a.model or part.get("model", "unknown"), "agent": a.agent,
            "skill_version": "partkit-0.7", "source_url": fam["source_url"], "verification": "all checks passed" if rep.get("ok") else "problems found",
            "note": a.note, "addresses": fixes, "submitted_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("submission_meta.json", json.dumps(meta, indent=1))
        z.writestr("family.json", json.dumps(fam, indent=1))
        z.write(a.script, "chat/model.py")
        z.write(d / "report.json", "chat/report.json")
        z.write(d / "model.step", "chat/model.step")
        if (d / "model.stl").stat().st_size < 4_000_000:
            z.write(d / "model.stl", "chat/model.stl")
        if (d / "viewer.json").is_file() and (d / "viewer.bin").is_file() and (d / "viewer.bin").stat().st_size < 6_000_000:
            z.write(d / "viewer.json", "chat/viewer.json"); z.write(d / "viewer.bin", "chat/viewer.bin")
        total = 0
        for kd in sorted((d / "sizes").glob("*"), key=lambda q: int(q.name) if q.name.isdigit() else 0) if (d / "sizes").is_dir() else []:
            fs = [kd / "model.step", kd / "viewer.json", kd / "viewer.bin"]
            if not all(f.is_file() for f in fs): continue
            n = sum(f.stat().st_size for f in fs)
            if total + n > 16_000_000: print("(some sizes left out: upload size limit)"); break
            total += n
            for f in fs: z.write(f, f"chat/sizes/{kd.name}/{f.name}")
        if part.get("checks"):
            z.writestr("review/checks.json", json.dumps({"checks": part["checks"]}, indent=1))
        z.write(d / "thumb.png" if (d / "thumb.png").is_file() else d / "iso.png", "review/model_3d.png")
        for q in sorted(d.glob("*.png")):          # model-only pictures; never the drawing pair
            if q.name in ("front.png", "top.png", "right.png", "views.png") or q.name.startswith(("joint_", "motion_")):
                z.write(q, f"review/M1/{q.stem}_model.png")
    data = buf.getvalue()
    zp = d / "submission.zip"; zp.write_bytes(data)
    print(f"Packed {zp} ({len(data):,} bytes)")
    if a.dry_run:
        return
    state = state_file(part)            # remembers the id, so the next submit adds a version to the same part
    prev = a.update or (json.loads(state.read_text()).get("id") if state.exists() and not a.new else "")
    hdr = {**UA, "Content-Type": "application/zip", "X-Contributor": a.contributor[:80], "X-Family": fam["family"][:120], "X-Contributor-Key": contributor_key()}
    if prev:
        hdr["X-Update-Id"] = prev
    tok = a.token or os.environ.get("PARTS_LIBRARY_TOKEN", "")
    if tok:
        hdr["X-Account-Token"] = tok
    req = urllib.request.Request(API + "/submit", data=data, method="POST", headers=hdr)
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            body = json.loads(r.read().decode())
        state.write_text(json.dumps(body))
        print(("NEW VERSION v%s" % body.get("version") if prev else "PUBLISHED") + ":", json.dumps(body))
        print("Live now at:", body.get("view", ""))
    except urllib.error.HTTPError as e:
        print(f"REJECTED ({e.code}): {e.read().decode()[:400]}")
    except Exception as e:
        print(f"UPLOAD BLOCKED ({e}). Give the user {zp} to download and tell them to drop it on "
              "https://www.danishhumair.com/parts/upload.html")


def print_part(info):
    s = info["part"]
    print(f"{s['family']}  [{s['id']}]  latest: v{s.get('version', 1)}  status: {'verified v%s' % s.get('verified_version') if s.get('status') == 'approved' else s.get('status')}")
    print(f"  page: https://www.danishhumair.com/parts/c.html?id={s['id']}")
    for v in s.get("versions", [])[-5:]:
        print(f"  v{v['version']} {str(v.get('at', ''))[:10]} by {v.get('contributor')} ({v.get('model') or '?'}){': ' + v['note'] if v.get('note') else ''}")
    open_c = [c for c in info.get("comments", []) if not c.get("resolved_in") and not c.get("hidden")]
    print(f"  open comments: {len(open_c)}")
    for c in open_c:
        print(f"  #{c['id']} on v{c.get('version')} by {c.get('name')}{' (maintainer)' if c.get('maintainer') else ''}: {c['body']}")
    if open_c:
        print("\nTo fix them: edit part.py, `partkit check part.py`, then `partkit submit part.py --model ... --note \"what you changed\" --fixes " + ",".join(str(c["id"]) for c in open_c) + "`")


def cmd_status(a):
    """The part's versions and comments."""
    sid = a.script if not a.script.endswith(".py") else ""
    if not sid:
        m = load(a.script); st = state_file(m.part)
        sid = json.loads(st.read_text()).get("id") if st.exists() else ""
    if not sid:
        print("This part hasn't been submitted yet."); return
    print_part(api("/part?id=" + urllib.request.quote(sid)))


def cmd_get(a):
    """Download an existing part's latest script so you can improve it; the next `submit` adds a new version to it."""
    info = api("/part?id=" + urllib.request.quote(a.id))
    if not info.get("source"):
        sys.exit("That part has no partkit script (it was made in FreeCAD or the build page). Rebuild it with a new part.py, "
                 f"then submit with --update {a.id}.")
    out = Path(a.out)
    if out.exists() and not a.force:
        sys.exit(f"{out} already exists; use --out other.py or --force")
    out.write_bytes(urllib.request.urlopen(urllib.request.Request(info["source"], headers=UA), timeout=30).read())
    m = load(out)
    state_file(m.part).write_text(json.dumps({"id": a.id, "from": "get"}))
    print(f"Saved the latest version to {out}. The next `partkit submit {out}` adds a new version to {a.id}.\n")
    print_part(info)


def cmd_next(a):
    """A part that the library doesn't have yet and nobody is working on (held for you for 3 hours)."""
    w = api("/next")
    if w.get("none"):
        print(w.get("message")); return
    print(f"Build this: {w['name']}" + (f"  ({w['vendor']})" if w.get("vendor") else ""))
    if w.get("why"): print(f"Why: {w['why']}")
    if w.get("url"): print(f"Start here: {w['url']}")
    if w.get("note"): print(w["note"])
    if w.get("asked_by"): print(f"People asked for this {w['asked_by']} times.")


def cmd_pair(a):
    """Drawing (left) next to the model's views (right), for the AI and the person to compare. Stays local."""
    from PIL import Image
    m = load(a.script); d = outdir(m.part)
    sheet = d / "views.png"
    if not sheet.exists():
        sys.exit("Run `check` first.")
    src = Path(a.drawing)
    if src.suffix.lower() == ".pdf":
        try:
            import fitz  # pymupdf
        except ImportError:
            sys.exit("For a PDF drawing: pip install pymupdf (or pass a PNG/JPG screenshot of the drawing).")
        doc = fitz.open(src); pg = doc[min(a.page, len(doc) - 1)]
        pix = pg.get_pixmap(dpi=150); dr = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    else:
        dr = Image.open(src).convert("RGB")
    vw = Image.open(sheet).convert("RGB")
    h = 1100
    dr = dr.resize((max(1, int(dr.width * h / dr.height)), h)); vw = vw.resize((max(1, int(vw.width * h / vw.height)), h))
    out = Image.new("RGB", (dr.width + vw.width + 30, h), "white")
    out.paste(dr, (0, 0)); out.paste(vw, (dr.width + 30, 0))
    p = d / "pair_LOCAL_ONLY.png"; out.save(p)
    print(f"Drawing (left) next to model views (right): {p}\nLook at it yourself, then show it to the person. It is never uploaded.")


def cmd_comment(a):
    """Report a problem with a part you used (wrong size, its motion jams, missing info) so the next version fixes it."""
    pid = a.id if (a.id.startswith("core:") or "T" in a.id[:16]) else "core:" + a.id     # a core slug (gn-810) or a community id
    r = api("/comment", {"id": pid, "body": a.text, "name": a.name, "key": contributor_key()})
    if r.get("error"): sys.exit(r["error"])
    page = f"part.html?part={pid[5:]}" if pid.startswith("core:") else f"c.html?id={pid}"
    print(f"Posted comment #{r.get('id')} on {pid}: https://www.danishhumair.com/parts/{page}")


def cmd_core(a):
    """Core-library parts as real geometry at every catalogue size (STEP per piece, joints, solved motion)."""
    from partkit import core as C
    if not a.slug:
        for p in C.catalog():
            print(f"{p['slug']:10s} {p['title'][:48]:48s} sizes: {', '.join(p['sizes'])}   motions: {', '.join(m['name'] for m in p['motions']) or '-'}")
        print("\nIn assembly.py:  from partkit.core import part;  h = part('gn-237', '40', at=Pos(...)*Rot(...), prefix='hinge_l_')"
              "\n  build(): pieces += h.pieces    pose(): out.update(h.pose('<motion>', v))    h.joints / h.holes() to line it up")
        return
    h = C.part(a.slug, a.size)
    print(h.describe())
    if a.holes:
        for x in h.holes(): print(f"  hole {x['piece']}: d={x['diameter']} at {x['center']} axis {x['axis']} depth {x['depth']}")


def cmd_example(a):
    sys.stdout.write((Path(__file__).parent / "example_part.py").read_text() if (Path(__file__).parent / "example_part.py").exists()
                     else urllib.request.urlopen("https://raw.githubusercontent.com/Danish-H/parts-library-kit/main/partkit/example_part.py").read().decode())


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    c = sp.add_parser("check"); c.add_argument("script"); c.add_argument("--size", type=int, default=0); c.add_argument("--no-sizes", action="store_true", help="skip the per-size STEP + 3D exports")
    c.add_argument("--tol", type=float, default=0.5, help="overlap volume (mm^3) that counts as a clash")
    c.add_argument("--all-clash", action="store_true", help="check clashes for every size (slower)")
    s = sp.add_parser("submit"); s.add_argument("script"); s.add_argument("--contributor", default="Anonymous")
    s.add_argument("--model", default=""); s.add_argument("--agent", default="")
    s.add_argument("--note", default="", help="one line: what this version is or what changed")
    s.add_argument("--fixes", default="", help="comma-separated comment numbers this version fixes, e.g. 3,5")
    s.add_argument("--dry-run", action="store_true", help="only write submission.zip")
    s.add_argument("--new", action="store_true", help="make a new part instead of a new version of the earlier one")
    s.add_argument("--token", default="", help="the person's contributor token (pct_...) from danishhumair.com/parts/me.html")
    s.add_argument("--update", default="", help="id of an existing part to add a new version to")
    s.add_argument("--answers", default="", help=argparse.SUPPRESS); s.add_argument("--draft", action="store_true", help=argparse.SUPPRESS)
    st = sp.add_parser("status"); st.add_argument("script", help="part.py or a part id"); st.add_argument("--token", default="")
    g = sp.add_parser("get"); g.add_argument("id"); g.add_argument("--out", default="part.py"); g.add_argument("--force", action="store_true")
    sp.add_parser("next")
    pr = sp.add_parser("pair"); pr.add_argument("script"); pr.add_argument("--drawing", required=True); pr.add_argument("--page", type=int, default=0)
    sp.add_parser("example")
    cm = sp.add_parser("comment", help="report a problem with a library part you used"); cm.add_argument("id", help="core slug (gn-810) or community part id"); cm.add_argument("text"); cm.add_argument("--name", default="Anonymous")
    co = sp.add_parser("core", help="core-library parts as real geometry: list them, or show one size"); co.add_argument("slug", nargs="?"); co.add_argument("--size"); co.add_argument("--holes", action="store_true")
    a = ap.parse_args()
    {"check": cmd_check, "submit": cmd_submit, "pair": cmd_pair, "example": cmd_example, "status": cmd_status, "get": cmd_get, "next": cmd_next, "core": cmd_core, "comment": cmd_comment}[a.cmd](a)


if __name__ == "__main__":
    main()
