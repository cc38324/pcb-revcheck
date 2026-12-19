"""Pad-aware, deterministic placement helpers. All locations are in mm, seen from above."""
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from math import ceil, dist, isfinite

from .board import BOTTOM, TOP, GeometryBoard
from .geometry import Point

Bounds = tuple[float, float, float, float]


def offset(point: Point, angle: int, side: int) -> Point:
    """Transform a footprint offset with EasyEDA's back-side mirror before rotation."""
    if side not in (TOP, BOTTOM) or angle not in (0, 90, 180, 270):
        raise ValueError("expected side 1/2 and a cardinal rotation")
    x, y = point
    if side == BOTTOM:
        y = -y
    return ((x, y), (-y, x), (-x, -y), (y, -x))[angle // 90]


@dataclass(frozen=True, slots=True)
class Target:
    pad: Point       # moving part's local pad centre
    point: Point     # fixed target in board coordinates
    weight: float = 1.0


@dataclass(frozen=True, slots=True)
class Pose:
    center: Point
    angle: int
    side: int
    bounds: Bounds   # includes caller's margin


def place_near(
    half_size: Point, targets: Iterable[Target], legal: Callable[[Bounds], bool], *,
    side: int = TOP, angles: Iterable[int] = (0, 90, 180, 270),
    step: float = .25, radius: float = 15.,
) -> Pose:
    """Minimize weighted squared pad distances on a global grid inside a legal region.

    half_size includes clearance around the footprint origin. Radius is measured
    from each rotation's unconstrained optimum. Ties prefer the first rotation.
    The caller owns board edges, courtyards, layer policy and keepouts.
    """
    targets = tuple(targets)
    if not targets or not all(isfinite(v) and v > 0 for v in (*half_size, step, radius)):
        raise ValueError("positive dimensions, step, radius and at least one target required")
    for t in targets:
        if not all(map(isfinite, (*t.pad, *t.point, t.weight))) or t.weight <= 0:
            raise ValueError("expected finite coordinates and positive weights")
    total = sum(t.weight for t in targets)
    best, score = None, float("inf")
    for angle in angles:
        # Complete the square once per orientation. The remaining cost depends
        # only on distance to the weighted centre, so whole rings can be pruned.
        centers = []
        for t in targets:
            dx, dy = offset(t.pad, angle, side)
            centers.append((t.point[0]-dx, t.point[1]-dy, t.weight))
        cx = sum(x*w for x, y, w in centers) / total
        cy = sum(y*w for x, y, w in centers) / total
        base = sum(((x-cx)**2 + (y-cy)**2)*w for x, y, w in centers)
        ix, iy = round(cx/step), round(cy/step)
        hx, hy = half_size if angle % 180 == 0 else half_size[::-1]
        for r in range(ceil(radius / step) + 1):
            if base + total * (max(0., r-.5)*step)**2 >= score:
                break
            for dx in range(-r, r+1):
                x = (ix+dx)*step
                for dy in range(-r, r+1) if abs(dx) == r else (-r, r):
                    y = (iy+dy)*step
                    d2 = (x-cx)**2 + (y-cy)**2
                    cost = base + total*d2
                    if d2 > radius**2 or cost >= score:
                        continue
                    bounds = (x-hx, y-hy, x+hx, y+hy)
                    if legal(bounds):
                        best, score = Pose((x, y), angle, side, bounds), cost
    if best is None:
        raise ValueError("no legal placement within search radius")
    return best


@dataclass(frozen=True, slots=True)
class Pair:
    source: str
    target: str
    max_mm: float

    def __post_init__(self):
        if (not all(isinstance(v, str) and v.strip() for v in (self.source, self.target))
                or self.source == self.target or type(self.max_mm) not in (float, int)
                or not isfinite(self.max_mm) or self.max_mm <= 0):
            raise ValueError("expected two different pad labels and a positive limit")


def measure_pairs(board: GeometryBoard, rules: Iterable[Pair]) -> list[dict]:
    """Read actual copper pad centres. Never infer a connection or pick a duplicate."""
    pads = defaultdict(list)
    for part in board.components:
        for pad in part.pads:
            if pad.number and pad.copper is not None:
                pads[pad.label].append(pad)
    results = []
    for rule in rules:
        for label in (rule.source, rule.target):
            if len(pads[label]) != 1:
                raise ValueError(f"{label} expected one copper pad, found {len(pads[label])}")
        a, b = pads[rule.source][0], pads[rule.target][0]
        if not a.net or a.net != b.net:
            raise ValueError(f"{a.label} ({a.net}) and {b.label} ({b.net}) require a shared net")
        length = dist(a.center, b.center)
        results.append(dict(source=a.label, target=b.label, net=a.net, distance_mm=round(length, 6),
                            max_mm=rule.max_mm, passed=length <= rule.max_mm + 1e-7))
    if not results:
        raise ValueError("expected at least one pad pair")
    return results
