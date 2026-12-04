"""Coordinates on the schematic sheet, X to the right and Y downward."""
from dataclasses import dataclass
import math


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    r: float
    d: float

    @property
    def w(self): return self.r-self.x

    @property
    def h(self): return self.d-self.y

    def pad(self, gap):
        return Rect(self.x-gap, self.y-gap, self.r+gap, self.d+gap)

    def at(self, point):
        x, y = point
        return Rect(self.x+x, self.y+y, self.r+x, self.d+y)

    def arr(self): return [self.x, self.y, self.r, self.d]

    def overlaps(self, r):
        return self.x < r.r and r.x < self.r and self.y < r.d and r.y < self.d

    def contains(self, p):
        return self.x <= p[0] <= self.r and self.y <= p[1] <= self.d


def bounds(points):
    points = list(points)
    return Rect(min(x for x, _ in points), min(y for _, y in points),
                max(x for x, _ in points), max(y for _, y in points))


def plus(a, b): return a[0]+b[0], a[1]+b[1]


def round_up(x, grid): return math.ceil(x/grid)*grid


def turn(p, rot):
    x,y=p
    return ((x,y),(y,-x),(-x,-y),(-y,x))[rot//90]


def intersects(a, b, c, d, pad=0.):
    return (min(a[0], b[0])-pad <= max(c[0], d[0]) and min(c[0], d[0])-pad <= max(a[0], b[0])
            and min(a[1], b[1])-pad <= max(c[1], d[1]) and min(c[1], d[1])-pad <= max(a[1], b[1]))


def paths(wire):
    return [wire['points'], *wire.get('branches', ())]


def segments(wire):
    for p in paths(wire):
        yield from zip(p, p[1:])


def move_wire(wire, p):
    def move(path): return [plus(q,p) for q in path]
    w = {**wire, 'points':move(wire['points'])}
    if 'branches' in wire: w['branches'] = [move(b) for b in wire['branches']]
    if wire['label'] is not None: w['label'] = plus(wire['label'],p)
    if 'flag' in wire: w['flag'] = {**wire['flag'], 'at':plus(wire['flag']['at'],p)}
    return w


def move_unit(unit,p):
    """Translate an unplaced or already placed symbol without changing its terminal IDs."""
    dest={**unit,'at':list(plus(unit.get('at',(0,0)),p))}
    for k in ('body','ink','reserved'):
        dest[k]=Rect(*unit[k]).at(p).arr()
    for k in ('tag_at','value_at'):
        dest[k]=plus(unit[k],p)
    dest['pins']=[{**s,**{k:plus(s[k],p) for k in ('at','end','text') if k in s}} for s in unit['pins']]
    return dest
