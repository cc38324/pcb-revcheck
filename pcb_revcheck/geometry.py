"""Small 2D geometry helpers. Coordinates are millimetres, with Y up."""

from dataclasses import dataclass
from itertools import pairwise
from math import asin, atan2, ceil, cos, dist, floor, isfinite, radians, sin, sqrt, tan, tau

Point = tuple[float, float]
Path2 = tuple[Point, ...]
MILS = 0.0254
EPS = 1e-8
CURVE_TOLERANCE = 0.002


def number(value, label: str = "数值") -> float:
    if type(value) not in (int, float):
        raise ValueError(f"{label} 必须为有限数值")
    try:
        result = float(value)
    except OverflowError:
        result = float("inf")
    if not isfinite(result):
        raise ValueError(f"{label} 必须为有限数值")
    return result


def rotate(p: Point, degrees: float) -> Point:
    t = radians(degrees % 360)
    return p[0] * cos(t) - p[1] * sin(t), p[0] * sin(t) + p[1] * cos(t)


def add(p: Point, q: Point) -> Point:
    return p[0] + q[0], p[1] + q[1]


def sub(p: Point, q: Point) -> Point:
    return p[0] - q[0], p[1] - q[1]


def edges(points: Path2):
    return pairwise(points)


def ring_edges(points: Path2):
    return pairwise((*points, points[0]))


def point_segment(p: Point, a: Point, b: Point) -> float:
    vx, vy = sub(b, a)
    xx, yy = sub(p, a)
    size = vx * vx + vy * vy
    t = max(0.0, min(1.0, (xx * vx + yy * vy) / size)) if size > 0 else 0
    return dist(p, (a[0] + t * vx, a[1] + t * vy))


def _side(a: Point, b: Point, p: Point) -> int:
    x, y = sub(b, a)
    u, v = sub(p, a)
    c = x * v - y * u
    threshold = EPS * (abs(x) + abs(y))
    return int(c > threshold) - int(c < -threshold)


def segments_touch(a: Point, b: Point, c: Point, d: Point) -> bool:
    if any(max(a[i], b[i]) + EPS < min(c[i], d[i])
           or max(c[i], d[i]) + EPS < min(a[i], b[i]) for i in (0, 1)):
        return False
    return _side(a, b, c) * _side(a, b, d) <= 0 and _side(c, d, a) * _side(c, d, b) <= 0


def segment_distance(a: Point, b: Point, c: Point, d: Point) -> float:
    if segments_touch(a, b, c, d):
        return 0.0
    return min(point_segment(a, c, d), point_segment(b, c, d),
               point_segment(c, a, b), point_segment(d, a, b))


def inside(p: Point, ring: Path2) -> bool:
    x, y = p
    hits = False
    for (a, b), (c, d) in ring_edges(ring):
        if (b > y) != (d > y) and x < a + (y - b) * (c - a) / (d - b):
            hits = not hits
    return hits


def on_board(p: Point, rings: tuple[Path2, ...]) -> bool:
    return sum(inside(p, ring) for ring in rings) % 2 == 1


def extent(points) -> tuple[float, float, float, float]:
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def rectangle(x0: float, y0: float, x1: float, y1: float) -> Path2:
    return ((x0, y0), (x1, y0), (x1, y1), (x0, y1))


@dataclass(frozen=True, slots=True)
class Shape:
    """A filled polygon, line segment or point, expanded by a circular radius."""

    points: Path2
    radius: float = 0.0

    def segments(self):
        if len(self.points) >= 3:
            return ring_edges(self.points)
        return iter(((self.points[0], self.points[-1]),))

    def bounds(self) -> tuple[float, float, float, float]:
        x0, y0, x1, y1 = extent(self.points)
        r = self.radius
        return x0 - r, y0 - r, x1 + r, y1 + r

    def gap(self, other: "Shape") -> float:
        if (len(self.points) >= 3 and inside(other.points[0], self.points)
                or len(other.points) >= 3 and inside(self.points[0], other.points)):
            return 0.0
        gap = min(segment_distance(a, b, c, d)
                  for a, b in self.segments() for c, d in other.segments())
        return max(0.0, gap - self.radius - other.radius)

    def edge_clearance(self, rings: tuple[Path2, ...]) -> float:
        """Signed margin to an edge, negative if outside or crossing the boundary."""
        gap = min(segment_distance(a, b, c, d)
                  for ring in rings for a, b in edges(ring) for c, d in self.segments())
        # A polygon can also enclose an entire cutout without crossing its edges.
        if (not all(on_board(p, rings) for p in self.points)
                or len(self.points) >= 3 and any(inside(ring[0], self.points) for ring in rings)):
            return -max(gap + self.radius, 2 * EPS)
        return gap - self.radius


def rounded_box(center: Point, w: float, h: float, angle: float, radius: float) -> Shape:
    r = max(0.0, min(w / 2, h / 2, radius))
    x, y = max(0.0, w / 2 - r), max(0.0, h / 2 - r)
    if x > EPS and y > EPS:
        pts = rectangle(-x, -y, x, y)
    elif x > EPS or y > EPS:
        pts = ((-x, -y), (x, y))
    else:
        pts = ((0.0, 0.0),)
    return Shape(tuple(add(center, rotate(p, angle)) for p in pts), r)


def arc(center: Point, radius: float, start: float, sweep: float, tolerance=CURVE_TOLERANCE) -> Path2:
    if not isfinite(radius) or radius <= 0 or not isfinite(sweep):
        raise ValueError("无效圆弧")
    if abs(sweep) < EPS:
        raise ValueError("圆弧角度不能为零")
    # asin-based form avoids losing the sagitta when tolerance/radius is small.
    max_step = min(tau / 24, 4 * asin(sqrt(min(1.0, tolerance / (2 * radius)))))
    segments = max(1, ceil(abs(sweep) / max_step)) if max_step else 100_001
    if segments > 100_000:
        raise ValueError("圆弧范围过大，无法按公差离散")
    return tuple((center[0] + radius * cos(a), center[1] + radius * sin(a))
                 for i in range(segments + 1) for a in (start + i * sweep / segments,))


def _chord_arc(start: Point, end: Point, angle: float) -> Path2:
    theta = radians(angle)
    if not EPS < abs(theta) < tau - EPS or dist(start, end) <= EPS:
        raise ValueError("无效的 ARC 起点、终点或角度")
    dx, dy = sub(end, start)
    h = 0.5 / tan(theta / 2)
    centre = (start[0] + dx / 2 - dy * h, start[1] + dy / 2 + dx * h)
    x, y = sub(start, centre)
    pts = arc(centre, dist(start, centre), atan2(y, x), theta)
    return (start, *pts[1:-1], end)


def _bezier(a: Point, b: Point, c: Point, d: Point, depth=0) -> Path2:
    if max(point_segment(b, a, d), point_segment(c, a, d)) <= CURVE_TOLERANCE:
        return (d,)
    if depth >= 16:
        raise ValueError("贝塞尔曲线范围过大，无法按公差离散")

    def mid(p, q):
        return (p[0] + q[0]) / 2, (p[1] + q[1]) / 2

    ab, bc, cd = mid(a, b), mid(b, c), mid(c, d)
    e, f = mid(ab, bc), mid(bc, cd)
    g = mid(e, f)
    return _bezier(a, ab, e, g, depth + 1) + _bezier(g, f, cd, d, depth + 1)


def eda_paths(raw) -> tuple[Path2, ...]:
    if not isinstance(raw, list) or not raw:
        raise ValueError("缺少 path")
    paths = raw if isinstance(raw[0], list) else [raw]
    return tuple(_eda_path(part) for part in paths)


def _eda_path(tokens: list) -> Path2:
    if not isinstance(tokens, list) or not tokens:
        raise ValueError("无效的 path 子路径")

    def point(i: int) -> Point:
        return number(tokens[i], "path X") * MILS, number(tokens[i + 1], "path Y") * MILS

    try:
        if tokens[0] == "CIRCLE":
            pts = arc(point(1), number(tokens[3], "圆半径") * MILS, 0, tau)
            return (*pts[:-1], pts[0])
        if tokens[0] == "R":
            origin = point(1)
            w, h = point(3)
            angle = number(tokens[5], "矩形角度") if len(tokens) > 5 else 0
            r = number(tokens[6], "圆角半径") * MILS if len(tokens) > 6 else 0
            if min(w, h) <= 0:
                raise ValueError("无效的矩形尺寸")
            r = max(0.0, min(r, w / 2, h / 2))
            if r <= EPS:
                pts = rectangle(0, -h, w, 0)
            else:
                pts = tuple(p for k, c in enumerate(rectangle(r, -h + r, w - r, -r))
                            for p in arc(c, r, radians(180 + 90 * k), tau / 4))
            pts = tuple(add(origin, rotate(p, angle)) for p in pts)
            return (*pts, pts[0])

        pts = [point(0)]
        mode, i = "L", 2
        while i < len(tokens):
            if isinstance(tokens[i], str):
                mode, i = tokens[i], i + 1
            if mode == "L":
                pts.append(point(i))
                i += 2
            elif mode in ("ARC", "CARC"):
                angle, end = number(tokens[i], "圆弧角度"), point(i + 1)
                if mode == "ARC":
                    pts.extend(_chord_arc(pts[-1], end, angle)[1:])
                else:
                    x, y = sub(pts[-1], end)
                    pts.extend(arc(end, dist(pts[-1], end), atan2(y, x), radians(angle))[1:])
                i += 3
                mode = "L"
            elif mode == "C":
                pts.extend(_bezier(pts[-1], point(i), point(i + 2), point(i + 4)))
                i += 6
            else:
                raise ValueError(f"不支持的 path 指令 {mode}")
        if len(pts) < 2:
            raise ValueError("path 至少需要两点")
        return tuple(pts)
    except IndexError as exc:
        raise ValueError("path 指令的参数不完整") from exc


def close_ring(points: Path2) -> Path2:
    return (*points[:-1], points[0]) if dist(points[0], points[-1]) <= EPS else (*points, points[0])


def closed_rings(paths: tuple[Path2, ...], tolerance: float) -> tuple[Path2, ...]:
    """Join endpoints within tolerance, then reject open, branching, or crossing loops."""
    rings: list[Path2] = []
    open_paths: list[Path2] = []
    endpoints: dict[tuple[int, int], list[tuple[int, int, Point]]] = {}

    def cell(p: Point) -> tuple[int, int]:
        return floor(p[0] / tolerance), floor(p[1] / tolerance)

    for path in paths:
        clean: list[Point] = []
        for p in path:
            if not clean or dist(clean[-1], p) > EPS:
                clean.append(p)
        if len(clean) < 2:
            raise ValueError("板框有零长度边")
        if len(clean) >= 3 and dist(clean[0], clean[-1]) <= tolerance:
            rings.append((*clean[:-1], clean[0]))
        else:
            i = len(open_paths)
            open_paths.append(tuple(clean))
            for j, p in enumerate((clean[0], clean[-1])):
                endpoints.setdefault(cell(p), []).append((i, j, p))
    links: dict[tuple[int, int], tuple[int, int]] = {}
    for (x, y), entries in endpoints.items():
        for i, j, p in entries:
            matches = [(k, l) for u in range(x - 1, x + 2) for v in range(y - 1, y + 2)
                       for k, l, q in endpoints.get((u, v), ())
                       if k != i and dist(p, q) <= tolerance]
            if len(matches) != 1:
                problem = "未闭合" if not matches else "存在分叉或重复端点"
                raise ValueError(f"板框{problem}，位置 ({p[0]:.4f}, {p[1]:.4f}) mm")
            links[i, j], = matches

    visited: set[int] = set()
    for i, path in enumerate(open_paths):
        if i in visited:
            continue
        visited.add(i)
        chain = list(path)
        k, end = links[i, 1]
        while k != i:
            if k in visited:
                raise ValueError("板框端点连接存在歧义")
            visited.add(k)
            other = open_paths[k][::-1] if end else open_paths[k]
            chain.extend(other[1:])
            k, end = links[k, 1 - end]
        if end != 0:
            raise ValueError("板框端点连接存在歧义")
        rings.append((*chain[:-1], chain[0]))
    _validate_rings(rings)
    return tuple(rings)


def _validate_rings(rings: list[Path2]) -> None:
    segments = []
    for ri, ring in enumerate(rings):
        if len(ring) < 4:
            raise ValueError("板框闭环少于三条边")
        for si, (a, b) in enumerate(edges(ring)):
            if dist(a, b) <= EPS:
                raise ValueError("板框有零长度边")
            segments.append((min(a[0], b[0]), max(a[0], b[0]), ri, si, a, b))
    # Sweep X to avoid comparing every chord of a tessellated curve with every other chord.
    active: list[tuple] = []
    for left, right, ri, si, a, b in sorted(segments):
        active = [item for item in active if item[0] + EPS >= left]
        for _, rj, sj, c, d in active:
            if ri == rj and abs(si - sj) in (1, len(rings[ri]) - 2):
                continue
            if segments_touch(a, b, c, d):
                raise ValueError("板框有自交、重叠或相接的闭环")
        active.append((right, ri, si, a, b))
    for ring in rings:
        pivot = ring[0]
        twice_area = sum(a * d - b * c for p, q in edges(ring)
                         for (a, b), (c, d) in ((sub(p, pivot), sub(q, pivot)),))
        if abs(twice_area) <= EPS:
            raise ValueError("板框闭环面积为零")
