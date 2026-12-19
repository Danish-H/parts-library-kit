"""Core-library parts as real, movable build123d geometry, at every catalogue size.

    from partkit.core import catalog, part
    catalog()                                   # every core part, its sizes and motions
    h = part("gn-237", "40", at=Pos(0, 0, 50) * Rot(0, 0, 90), prefix="hinge_l_")
    h.pieces                                    # [{"name", "shape", "color"}] placed in your assembly, ready for build()
    h.pose("HingeRevolute", 45)                 # {piece name: Location} for your pose(), solved by FreeCAD's assembly solver
    h.joints                                    # joint axes in your assembly's coordinates (origin, axis, range)
    h.holes()                                   # mounting holes: centre, axis, diameter, in your coordinates

Each size was exported from the part's parametric FreeCAD model (size selector set, recomputed): one STEP solid per
piece, plus the joints and the motion as solved at that size. Files are downloaded once and cached in ~/.cache/partkit.
"""
import json, math, os, urllib.request
from pathlib import Path

SOURCES = ["https://raw.githubusercontent.com/Danish-H/parts-library-kit/main/core",
           "https://www.danishhumair.com/parts/data/core"]
UA = {"User-Agent": "partkit-core/0.9"}
CACHE = Path(os.environ.get("PARTKIT_CACHE", Path.home() / ".cache" / "partkit" / "core"))
PAL = ["#7d93ad", "#c99a62", "#9aa0a6", "#7fa383", "#b38ab3", "#c4b86a", "#73b3b8", "#cc7a7a"]


def _fetch(rel):
    dst = CACHE / rel
    if dst.exists() and dst.stat().st_size:
        return dst
    local = os.environ.get("PARTKIT_CORE_DIR")          # a local copy of the core folder (offline use, tests)
    if local and (Path(local) / rel).exists():
        return Path(local) / rel
    err = None
    for base in SOURCES:
        try:
            data = urllib.request.urlopen(urllib.request.Request(f"{base}/{rel}", headers=UA), timeout=60).read()
            dst.parent.mkdir(parents=True, exist_ok=True); dst.write_bytes(data); return dst
        except Exception as e:
            err = e
    raise RuntimeError(f"could not download {rel}: {err}")


def catalog():
    """All core parts: [{slug, title, family, sizes: [label...], motions: [...], pieces: [...]}]."""
    return json.loads(_fetch("index.json").read_text())["parts"]


def _mat_loc(m):
    """fc_export 3x4 row-major matrix -> build123d Location."""
    from build123d import Location
    from OCP.gp import gp_Trsf
    t = gp_Trsf(); t.SetValues(*m)
    return Location(t)


def _quat(m):
    r = [[m[0], m[1], m[2]], [m[4], m[5], m[6]], [m[8], m[9], m[10]]]
    tr = r[0][0] + r[1][1] + r[2][2]
    if tr > 0:
        s = math.sqrt(tr + 1) * 2; return [(r[2][1] - r[1][2]) / s, (r[0][2] - r[2][0]) / s, (r[1][0] - r[0][1]) / s, s / 4]
    i = max(range(3), key=lambda k: r[k][k]); j, k = (i + 1) % 3, (i + 2) % 3
    s = math.sqrt(1 + r[i][i] - r[j][j] - r[k][k]) * 2
    q = [0, 0, 0, 0]; q[i] = s / 4; q[j] = (r[j][i] + r[i][j]) / s; q[k] = (r[k][i] + r[i][k]) / s; q[3] = (r[k][j] - r[j][k]) / s
    return q


def _qmat(q, t):
    x, y, z, w = q
    return [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w), t[0],
            2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w), t[1],
            2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y), t[2]]


def _lerp_pose(a, b, u):
    """Interpolate two 3x4 poses (slerp rotation, lerp translation)."""
    qa, qb = _quat(a), _quat(b)
    d = sum(x * y for x, y in zip(qa, qb))
    if d < 0: qb = [-x for x in qb]; d = -d
    if d > 0.9995: q = [x + (y - x) * u for x, y in zip(qa, qb)]
    else:
        th = math.acos(min(1, d)); s = math.sin(th)
        q = [(math.sin((1 - u) * th) * x + math.sin(u * th) * y) / s for x, y in zip(qa, qb)]
    n = math.sqrt(sum(x * x for x in q)); q = [x / n for x in q]
    t = [a[3] + (b[3] - a[3]) * u, a[7] + (b[7] - a[7]) * u, a[11] + (b[11] - a[11]) * u]
    return _qmat(q, t)


class CorePart:
    def __init__(self, slug, size=None, at=None, prefix=""):
        from build123d import Location, import_step
        idx = json.loads(_fetch(f"{slug}/index.json").read_text())
        ok = [s for s in idx["sizes"] if s["ok"]]
        if not ok: raise ValueError(f"{slug}: no exported sizes")
        labels = [s["label"] for s in ok]
        size = str(size) if size is not None else labels[0]
        if size not in labels: raise ValueError(f"{slug}: size {size!r} not available; sizes: {labels}")
        self.slug, self.size, self.title, self.sizes = slug, size, idx["title"], labels
        self.info = json.loads(_fetch(f"{slug}/{size}/info.json").read_text())
        self.at = at or Location(); self.prefix = prefix
        self._names = [p["name"] for p in self.info["parts"]]
        self.rest = {p["name"]: _mat_loc(p["pose"]) for p in self.info["parts"]}
        self.pieces = []
        for i, p in enumerate(self.info["parts"]):
            sh = import_step(str(_fetch(f"{slug}/{size}/{p['name']}.step")))
            self.pieces.append({"name": prefix + p["name"], "shape": sh.moved(self.at * self.rest[p["name"]]),
                                "color": PAL[i % len(PAL)], "label": p.get("label", p["name"])})
        self.grounded = self.info.get("grounded", [])
        self.motions = {m["label"]: m for m in self.info.get("motions", []) if m.get("frames")}
        self.joints = []
        for j in self.info.get("joints", []):
            if "frame1" not in j or j.get("suppressed"): continue
            f = self.at * _mat_loc(j["frame1"])
            o = f.position; z = f * Location((0, 0, 1)); ax = (z.position - o)
            m = self.motions.get(j["label"]) or {}
            self.joints.append({"name": j["label"], "type": j["type"], "pieces": [prefix + (j["part1"] or "?"), prefix + (j["part2"] or "?")],
                                "origin": tuple(round(c, 4) for c in o), "axis": tuple(round(c, 6) for c in ax),
                                "range": (m.get("lo"), m.get("hi"), m.get("unit")) if m else None})

    def motion_names(self):
        return list(self.motions)

    def pose(self, motion, v):
        """{piece name: Location} to move this part's pieces to joint value v (deg or mm), for your pose()."""
        if motion not in self.motions:
            raise ValueError(f"{self.slug}: no motion {motion!r}; motions: {list(self.motions)}")
        F = [f for f in self.motions[motion]["frames"] if f.get("ok", True)]
        if not F: return {}
        v = min(max(v, F[0]["v"]), F[-1]["v"]) if F[0]["v"] <= F[-1]["v"] else v
        i = 0
        while i < len(F) - 2 and F[i + 1]["v"] < v: i += 1
        a, b = F[i], F[min(i + 1, len(F) - 1)]
        u = 0 if b["v"] == a["v"] else max(0.0, min(1.0, (v - a["v"]) / (b["v"] - a["v"])))
        out = {}
        for k, n in enumerate(self._names):
            P = _mat_loc(_lerp_pose(a["poses"][k], b["poses"][k], u))
            d = self.at * P * self.rest[n].inverse() * self.at.inverse()
            if (d.position.length > 1e-6) or any(abs(x) > 1e-6 for x in d.orientation):
                out[self.prefix + n] = d
        return out

    def holes(self, max_diameter=40):
        """Mounting holes (concave cylinders) of every piece, in assembly coordinates: [{piece, center, axis, diameter, depth}]."""
        from OCP.BRepAdaptor import BRepAdaptor_Surface
        from OCP.GeomAbs import GeomAbs_Cylinder
        out = []
        for pc in self.pieces:
            for f in pc["shape"].faces():
                s = BRepAdaptor_Surface(f.wrapped)
                if s.GetType() != GeomAbs_Cylinder: continue
                cyl = s.Cylinder(); r = cyl.Radius()
                if 2 * r > max_diameter: continue
                ax = cyl.Axis(); o, d = ax.Location(), ax.Direction()
                O = (o.X(), o.Y(), o.Z()); D = (d.X(), d.Y(), d.Z())
                pt = f.position_at(0.5, 0.5); n = f.normal_at(pt)                 # a point on the wall and its outward normal
                t = sum((pt_ - o_) * d_ for pt_, o_, d_ in zip((pt.X, pt.Y, pt.Z), O, D))
                radial = [o_ + t * d_ - pt_ for o_, d_, pt_ in zip(O, D, (pt.X, pt.Y, pt.Z))]
                if sum(r_ * n_ for r_, n_ in zip(radial, (n.X, n.Y, n.Z))) <= 0: continue     # convex (a pin), not a hole
                bb = f.bounding_box(); mid = ((bb.min.X + bb.max.X) / 2, (bb.min.Y + bb.max.Y) / 2, (bb.min.Z + bb.max.Z) / 2)
                ts = [sum((c_ - o_) * d_ for c_, o_, d_ in zip(corner, O, D)) for corner in
                      [(x, y, z) for x in (bb.min.X, bb.max.X) for y in (bb.min.Y, bb.max.Y) for z in (bb.min.Z, bb.max.Z)]]
                depth = max(ts) - min(ts) - 0.0; tm = sum((c_ - o_) * d_ for c_, o_, d_ in zip(mid, O, D))
                cen = tuple(o_ + tm * d_ for o_, d_ in zip(O, D))
                depth = min(depth, max(ts) - min(ts))
                out.append({"piece": pc["name"], "center": tuple(round(x, 3) for x in cen), "axis": (round(d.X(), 4), round(d.Y(), 4), round(d.Z(), 4)),
                            "diameter": round(2 * r, 3), "depth": round(depth, 3)})
        seen, uniq = set(), []
        for h in out:                                     # one entry per hole even if its wall is split into faces
            k = (h["piece"], h["diameter"]) + tuple(round(x, 1) for x in h["center"])
            if k not in seen: seen.add(k); uniq.append(h)
        return uniq

    def describe(self):
        lines = [f"{self.title} ({self.slug}) size {self.size}   sizes: {', '.join(self.sizes)}",
                 "pieces: " + ", ".join(p["name"] for p in self.pieces) + (f"   (fixed: {', '.join(self.prefix + g for g in self.grounded)})" if self.grounded else "")]
        for j in self.joints:
            r = j["range"]; lines.append(f"joint {j['name']} ({j['type']}) {j['pieces'][0]} -> {j['pieces'][1]}  origin {j['origin']} axis {j['axis']}"
                                         + (f"  range {r[0]:g}..{r[1]:g} {r[2]}" if r and r[0] is not None else "  (not driven)"))
        for p in self.pieces:
            b = p["shape"].bounding_box(); lines.append(f"  {p['name']}: bbox {tuple(round(x, 2) for x in b.min)} .. {tuple(round(x, 2) for x in b.max)}")
        return "\n".join(lines)


def part(slug, size=None, at=None, prefix=""):
    """A core-library part at one catalogue size, placed at `at` (a build123d Location) with piece names prefixed."""
    return CorePart(slug, size, at, prefix)
