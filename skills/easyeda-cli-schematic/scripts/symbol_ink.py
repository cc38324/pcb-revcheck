"""Measure the visible schematic body using its symbol-library primitives."""
import math

from geometry import bounds,orient
from read_eda import api_point


OUT = {0:(-1,0),90:(0,1),180:(1,0),270:(0,-1)}


def down(b,x='x',y='y'):
    xx,yy=api_point(b,x,y)
    return xx,-yy


def pin_points(b,rotation,mirror=False):
    x,y=orient(down(b),rotation,mirror)
    direction=OUT.get((b.get('rotation') or 0)%360)
    if direction is None:raise ValueError('non-orthogonal symbol pin')
    dx,dy=orient(direction,rotation,mirror)
    length=b.get('length') or 0
    return (x,y),(dx,dy),(x-dx*length,y-dy*length)


def arc_extrema(a,m,z):
    x,y=a; u,v=m; r,s=z
    den=2*(x*(v-s)+u*(s-y)+r*(y-v))
    if abs(den)<1e-7:return [a,m,z]
    rad=[xx*xx+yy*yy for xx,yy in (a,m,z)]
    cx=sum(q*w for q,w in zip(rad,(v-s,s-y,y-v)))/den
    cy=sum(q*w for q,w in zip(rad,(r-u,x-r,u-x)))/den
    radius=math.hypot(x-cx,y-cy)
    start,mid,end=[math.atan2(yy-cy,xx-cx) for xx,yy in (a,m,z)]
    tau=math.tau
    sign=1 if (mid-start)%tau<=(end-start)%tau else -1
    points=[a,m,z]
    for ang in (0,math.pi/2,math.pi,3*math.pi/2):
        if sign*(ang-start)%tau<=sign*(end-start)%tau:
            points.append((cx+math.cos(ang)*radius,cy+math.sin(ang)*radius))
    return points


def outline(rows,part,rotation,mirror=False):
    points=[]
    for kind,_,b in rows:
        if b.get('partId') and b['partId']!=part:continue
        if kind=='RECT':
            points.extend(down(b,'dotX'+n,'dotY'+n) for n in ('1','2'))
        elif kind=='POLY':
            points.extend(down({**p,'yAxisDirection':b.get('yAxisDirection')}) for p in b['points'])
        elif kind=='CIRCLE':
            x,y=down(b,'centerX','centerY'); r=b['radius']
            points.extend(((x-r,y-r),(x+r,y+r)))
        elif kind=='ARC':
            points.extend(arc_extrema(*(down(b,n+'X',n+'Y') for n in ('start','refer','end'))))
        elif kind=='LINE':
            points.extend(down(b,n+'X',n+'Y') for n in ('start','end'))
    if not points:
        bb=next(b.get('BBOX') for k,i,b in rows if k=='PART' and i==part)
        if bb and len(bb)==4:points=[(bb[0],-bb[1]),(bb[2],-bb[3])]
    return bounds(orient(p,rotation,mirror) for p in points).arr() if points else None
