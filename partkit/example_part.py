# Example part script for partkit.py (format: https://www.danishhumair.com/parts/chat.md).
# A simple two-leaf butt hinge with a pin. Dimensions are illustrative, not from a manufacturer drawing.
from build123d import *

part = {
    "family": "EXAMPLE-HINGE",
    "title": "Example: two-leaf butt hinge (illustrative dimensions)",
    "vendor": "example",
    "source_url": "",
    "model": "hand-written example",
    "sizes": [
        {"label": "40 x 40", "L": 40, "W": 40, "t": 2.0, "d": 6, "hole": 4.5},
        {"label": "50 x 50", "L": 50, "W": 50, "t": 2.5, "d": 8, "hole": 5.5},
        {"label": "60 x 60", "L": 60, "W": 60, "t": 3.0, "d": 10, "hole": 6.6},
    ],
    "defaults": {"knuckles": 5, "gap": 0.3},
    # Every way the part moves. pose() below says where each moving piece is for a value between min and max.
    # "states" are named positions people care about (optional).
    "motions": [{"name": "swing", "min": -90, "max": 90, "unit": "deg", "states": {"flat": 0, "folded": 90}}],
    "facts": {"components": "two leaves, one pin", "motion": "leaf B turns -90 to +90 degrees about the pin", "mounting": "2 holes per leaf"},
    "doubts": ["Hole positions are guesses for this example"],
}


def turn(origin, axis, deg):
    """Rotation by deg degrees about the axis through `origin` with direction `axis`."""
    return Pos(*origin) * Location((0, 0, 0), axis, deg) * Pos(*[-x for x in origin])


def pose(p, motion, v):
    """Where each MOVING piece is when `motion` is at value v. Return {piece name: Location}; others stay put.
    Chains: multiply, e.g. caster wheel = swivel * spin.  Coupled parts (telescoping slides): give each piece its own
    share of v.  Closed loops (toggle clamps, folding stays): solve the other angles from v here, with plain math."""
    if motion == "swing":
        return {"leaf_b": turn((0, 0, 0), (0, 0, 1), v)}
    return {}


def dims(p):
    """Catalog dimensions to draw on the 3D view, in the rest pose: two points per symbol in the size table.
    partkit check measures each one and flags it if it doesn't match the table, so pick points on real edges/faces."""
    L, W, t, d = p["L"], p["W"], p["t"], p["d"]
    return [
        {"symbol": "L", "p1": (W / 2, t / 2, 0), "p2": (W / 2, t / 2, L)},                    # leaf length, along the pin
        {"symbol": "W", "p1": (-W / 2, t / 2, 0), "p2": (W / 2, t / 2, 0)},                   # open width, both leaves
        {"symbol": "d", "kind": "diameter", "p1": (-d / 2, 0, L / 2), "p2": (d / 2, 0, L / 2)},  # knuckle diameter, middle knuckle
        {"symbol": "t", "p1": (W / 2, -t / 2, L), "p2": (W / 2, t / 2, L)},                   # leaf thickness
    ]


def build(p):
    L, W, t, d, n, g = p["L"], p["W"], p["t"], p["d"], p["knuckles"], p["gap"]
    kh = L / n

    def leaf(side):
        # plate beside the pin axis (Z), on +X (side=1) or -X (side=-1); starts clear of the other leaf's knuckles
        x0 = side * (d / 2 + g)
        x1 = side * W / 2
        plate = Pos((x0 + x1) / 2, 0, L / 2) * Box(abs(x1 - x0), t, L)
        for z in (L * 0.25, L * 0.75):
            plate -= Pos(side * W / 3, 0, z) * Rot(90, 0, 0) * Cylinder(p["hole"] / 2, 3 * t)
        return plate

    def knuckle(i, side):
        z0 = i * kh + g / 2
        k = Pos(0, 0, z0 + (kh - g) / 2) * Cylinder(d / 2, kh - g)
        web = Pos(side * d / 4, 0, z0 + (kh - g) / 2) * Box(d / 2 + g + 0.02, t, kh - g)   # joins knuckle to its plate
        return k + web

    a, b = leaf(1), leaf(-1)
    for i in range(n):
        if i % 2 == 0:
            a += knuckle(i, 1)
        else:
            b += knuckle(i, -1)
    bore = Pos(0, 0, L / 2) * Cylinder(d / 4 + 0.1, L + 2)
    a -= bore
    b -= bore
    pin = Pos(0, 0, L / 2) * Cylinder(d / 4, L)
    return [
        {"name": "leaf_a", "shape": a, "color": "#7d93ad"},
        {"name": "leaf_b", "shape": b, "color": "#c99a62"},
        {"name": "pin", "shape": pin, "color": "#9aa0a6"},
    ]
