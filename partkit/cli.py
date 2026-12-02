#!/usr/bin/env python3
"""partkit: build, check, picture and submit a library part from a chat app's own sandbox.

No FreeCAD needed: uses build123d (the OpenCASCADE kernel, `pip install build123d matplotlib`).
Instructions for the AI: https://www.danishhumair.com/parts/chat.md

  partkit example > part.py                  # a worked example to start from
  partkit check part.py                      # build every size, find clashes, export STEP/STL, render pictures
  partkit check part.py --size 2             # pictures for size index 2 (default: the first size)
  partkit pair part.py --drawing drawing.png # vendor drawing next to the model views (local only, never uploaded)
  partkit submit part.py --contributor "Name" --answers answers.json [--token pct_...] [--draft]
  partkit status part.py                     # review state and maintainer feedback for this part

(`python partkit.py ...` works the same if you only have this file.)

part.py defines a dict `part` (family, sizes, joints, checks, ...) and `def build(p)` that returns a list of
{"name": str, "shape": build123d shape, "color": "#rrggbb" (optional)}; p = defaults merged with one size row.
Everything is written to ./out/<family>/.
"""
import argparse, importlib.util, io, json, math, os, sys, traceback, urllib.request, zipfile
from datetime import datetime, timezone
from pathlib import Path

API = "https://parts-library-api.danishhumair.workers.dev"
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


def moved(shape, j, v):
    from build123d import Axis, Vector, Pos
    o, a = j.get("origin", [0, 0, 0]), j.get("axis", [0, 0, 1])
    if j.get("type") in ("slider", "prismatic"):
        n = math.sqrt(sum(x * x for x in a)) or 1
        return Pos(*(x / n * v for x in a)) * shape
    return shape.rotate(Axis(tuple(o), tuple(a)), v)


def overlap(a, b):
    try:
        x = a & b
        return float(getattr(x, "volume", 0) or 0)
    except Exception:
        return 0.0


def clashes(items, joints, tol):
    """Pairwise overlap volumes at rest and at each joint's min / middle / max."""
    poses = [("rest", None, 0)]
    for j in joints:
        lo, hi = float(j.get("min", 0)), float(j.get("max", 0))
        poses += [(f"{j.get('name', 'joint')}={v:g}", j, v) for v in (lo, (lo + hi) / 2, hi)]
    found = []
    for label, j, v in poses:
        shapes = {it["name"]: (moved(it["shape"], j, v) if j and it["name"] in j.get("moving", []) else it["shape"]) for it in items}
        names = list(shapes)
        for x in range(len(names)):
            for y in range(x + 1, len(names)):
                vol = overlap(shapes[names[x]], shapes[names[y]])
                if vol > tol:
                    found.append({"pose": label, "parts": [names[x], names[y]], "overlap_mm3": round(vol, 3)})
    return found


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
    for it in items:
        shape = it["shape"]
        if pose and it["name"] in pose[0].get("moving", []):
            shape = moved(shape, pose[0], pose[1])
        verts, tris = shape.tessellate(0.05, 0.3)
        V = np.array([[v.X, v.Y, v.Z] for v in verts]); T = np.array(tris)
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
    report = {"family": part.get("family"), "sizes": [], "ok": True}
    for i in range(len(sizes)):
        row = {"index": i, "label": sizes[i].get("label", f"size {i + 1}")}
        try:
            items = run_build(m, i)
            row["parts"] = {it["name"]: {"bbox_min": bbox(it["shape"])[0], "bbox_max": bbox(it["shape"])[1],
                                         "volume_mm3": round(float(it["shape"].volume), 2), "valid": valid(it["shape"])} for it in items}
            row["clashes"] = clashes(items, part.get("joints", []), a.tol) if (i == a.size or a.all_clash) else "not checked (use --all-clash)"
            if any(not p["valid"] or p["volume_mm3"] <= 0 for p in row["parts"].values()) or (isinstance(row["clashes"], list) and row["clashes"]):
                report["ok"] = False
        except Exception as e:
            row["error"] = f"{type(e).__name__}: {e}"; row["trace"] = traceback.format_exc().splitlines()[-4:]; report["ok"] = False
        report["sizes"].append(row)
        print(f"[{i}] {row['label']}: " + ("ERROR " + row["error"] if "error" in row else
              f"{len(row['parts'])} parts, clashes: {row['clashes'] if isinstance(row['clashes'], str) else len(row['clashes'])}"))
    # pictures + exports for the chosen size
    i = a.size
    items = run_build(m, i)
    label = sizes[i].get("label", "")
    pics = []
    for v in ("iso", "front", "top", "right"):
        p = d / f"{v}.png"; render(items, p, v, f"{part.get('family', '')} {label} · {v}"); pics.append(p)
    render(items, d / "thumb.png", "iso", "", transparent=True)
    for j in part.get("joints", [])[:2]:
        for v in (j.get("min", 0), j.get("max", 0)):
            p = d / f"joint_{j.get('name', 'j')}_{v:g}.png"
            render(items, p, "iso", f"{j.get('name', 'joint')} at {v:g}{'' if j.get('type') in ('slider', 'prismatic') else '°'}", pose=(j, float(v))); pics.append(p)
    contact_sheet(pics, d / "views.png")
    from build123d import Compound, export_step, export_stl
    comp = Compound(children=[it["shape"] for it in items])
    export_step(comp, str(d / "model.step")); export_stl(comp, str(d / "model.stl"))
    report["pictures"] = [str(p) for p in pics]; report["picture_sheet"] = str(d / "views.png")
    (d / "report.json").write_text(json.dumps(report, indent=1))
    print(f"\n{'ALL GOOD' if report['ok'] else 'PROBLEMS FOUND'}: report {d / 'report.json'}")
    print(f"Show the user: {d / 'views.png'} (also iso/front/top/right and joint pictures in {d})")
    print(f"Files: {d / 'model.step'}, {d / 'model.stl'}")


def cmd_submit(a):
    m = load(a.script); part = m.part; d = outdir(part)
    if not (d / "report.json").exists():
        sys.exit("Run `check` first.")
    ans = json.loads(Path(a.answers).read_text()) if a.answers else {}
    checks = part.get("checks", [])
    got = {c.get("id"): c for c in ans.get("checks", [])}
    answered = [c for c in checks if got.get(c.get("id"), {}).get("answer")]
    no = any(got[c["id"]]["answer"] == "no" for c in answered)
    overall = "not reviewed yet (draft, waiting for the contributor)" if a.draft else ans.get("overall") or ("not reviewed" if not answered else "has problems" if no else "looks right" if len(answered) == len(checks) else "partly checked by contributor")
    fam = {"family": str(part.get("family", "Unnamed part")), "title": part.get("title", ""), "vendor": part.get("vendor", ""),
           "source_url": part.get("source_url", ""), "units": "mm", "sizes": part.get("sizes", []), "joints": part.get("joints", []),
           "components": part.get("facts", {}).get("components", ""), "states_and_motion": part.get("facts", {}).get("motion", ""),
           "mounting": part.get("facts", {}).get("mounting", ""), "doubts": part.get("doubts", []), "build": "chat sandbox (build123d / OpenCASCADE)"}
    meta = {"family": fam["family"], "contributor": a.contributor, "model": a.model or part.get("model", "unknown"), "agent": a.agent,
            "skill_version": "partkit-0.1", "source_url": fam["source_url"], "verification": "chat build (not FreeCAD)", "human_review": overall,
            "note": a.note, "draft": bool(a.draft), "submitted_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("submission_meta.json", json.dumps(meta, indent=1))
        z.writestr("family.json", json.dumps(fam, indent=1))
        z.write(a.script, "chat/model.py")
        z.write(d / "report.json", "chat/report.json")
        z.write(d / "model.step", "chat/model.step")
        if (d / "model.stl").stat().st_size < 4_000_000:
            z.write(d / "model.stl", "chat/model.stl")
        z.writestr("review/checks.json", json.dumps({"checks": checks}, indent=1))
        z.writestr("review/confirmation.json", json.dumps({"overall": overall, "checks": list(got.values()),
                                                           "corrections": [c.get("note") for c in got.values() if c.get("note")]}, indent=1))
        z.write(d / "thumb.png" if (d / "thumb.png").is_file() else d / "iso.png", "review/model_3d.png")
        for p in sorted(d.glob("*.png")):          # model-only pictures; never the drawing pair
            if p.name in ("front.png", "top.png", "right.png", "views.png") or p.name.startswith("joint_"):
                z.write(p, f"review/M1/{p.stem}_model.png")
    data = buf.getvalue()
    zp = d / "submission.zip"; zp.write_bytes(data)
    print(f"Packed {zp} ({len(data):,} bytes)")
    if a.dry_run:
        return
    state = d / "submission.json"            # remembers the id, so the next submit updates the same entry
    prev = a.update or (json.loads(state.read_text()).get("id") if state.exists() and not a.new else "")
    hdr = {"Content-Type": "application/zip", "User-Agent": "partkit/0.4 (+https://www.danishhumair.com/parts)",
           "X-Contributor": a.contributor[:80], "X-Family": fam["family"][:120], "X-Contributor-Key": contributor_key()}
    if prev:
        hdr["X-Update-Id"] = prev
    tok = a.token or os.environ.get("PARTS_LIBRARY_TOKEN", "")
    if tok:
        hdr["X-Account-Token"] = tok
    req = urllib.request.Request(API + "/submit", data=data, method="POST", headers=hdr)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            body = json.loads(r.read().decode())
        state.write_text(json.dumps(body))
        print(("UPDATED" if prev else "SUBMITTED") + (" AS DRAFT" if a.draft else "") + ":", json.dumps(body))
        print("Link:", body.get("view", ""))
    except Exception as e:
        print(f"UPLOAD BLOCKED ({e}). Give the user {zp} to download and tell them to drop it on "
              "https://www.danishhumair.com/parts/upload.html")


def cmd_status(a):
    """Status, second checks and maintainer feedback for the parts submitted from this sandbox."""
    m = load(a.script); d = outdir(m.part)
    state = d / "submission.json"
    sid = json.loads(state.read_text()).get("id") if state.exists() else ""
    req = urllib.request.Request(API + "/mine", data=json.dumps({"key": contributor_key(), "token": a.token or os.environ.get("PARTS_LIBRARY_TOKEN", "")}).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "partkit/0.4 (+https://www.danishhumair.com/parts)"})
    subs = json.loads(urllib.request.urlopen(req, timeout=30).read().decode()).get("submissions", [])
    subs = [s for s in subs if not sid or s["id"] == sid] or subs
    if not subs:
        print("No submissions from this sandbox yet."); return
    for s in subs:
        print(f"{s['family']}  [{s['id']}]  status: {s.get('status')}  version: {s.get('version', 1)}  review: {s.get('human_review')}")
        for f in s.get("feedback", []):
            print(f"  MAINTAINER ({f.get('action')}, {f.get('at', '')[:10]}): {f.get('note')}")
        for r in s.get("reviews", []):
            print(f"  SECOND CHECK by {r.get('name')}: {r.get('overall')} {('- ' + r['comment']) if r.get('comment') else ''}")
    if any(s.get("status") == "changes_requested" for s in subs):
        print("\nChanges were requested: fix part.py, run `partkit check`, show the person, then `partkit submit` to update the same entry.")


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


def cmd_example(a):
    sys.stdout.write((Path(__file__).parent / "example_part.py").read_text() if (Path(__file__).parent / "example_part.py").exists()
                     else urllib.request.urlopen("https://raw.githubusercontent.com/Danish-H/parts-library-kit/main/partkit/example_part.py").read().decode())


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    c = sp.add_parser("check"); c.add_argument("script"); c.add_argument("--size", type=int, default=0)
    c.add_argument("--tol", type=float, default=0.5, help="overlap volume (mm^3) that counts as a clash")
    c.add_argument("--all-clash", action="store_true", help="check clashes for every size (slower)")
    s = sp.add_parser("submit"); s.add_argument("script"); s.add_argument("--contributor", default="Anonymous")
    s.add_argument("--answers", default=""); s.add_argument("--model", default=""); s.add_argument("--agent", default="chat app sandbox")
    s.add_argument("--note", default=""); s.add_argument("--dry-run", action="store_true", help="only write submission.zip")
    s.add_argument("--draft", action="store_true", help="submit now as an unverified draft; a later submit updates it")
    s.add_argument("--new", action="store_true", help="make a new entry instead of updating the earlier one")
    s.add_argument("--token", default="", help="the person's contributor token (pct_...) from danishhumair.com/parts/me.html, links the part to their account")
    s.add_argument("--update", default="", help="id of an earlier submission to update (needs the same key or the owner's --token)")
    st = sp.add_parser("status"); st.add_argument("script"); st.add_argument("--token", default="")
    pr = sp.add_parser("pair"); pr.add_argument("script"); pr.add_argument("--drawing", required=True); pr.add_argument("--page", type=int, default=0)
    sp.add_parser("example")
    a = ap.parse_args()
    {"check": cmd_check, "submit": cmd_submit, "pair": cmd_pair, "example": cmd_example, "status": cmd_status}[a.cmd](a)


if __name__ == "__main__":
    main()
