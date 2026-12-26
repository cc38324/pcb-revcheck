"""Build mechanical assemblies from the native board, using millimetres and top copper Z=0.

Install pcb-revcheck[assembly] for this optional module. The JSON manifest accepted
by the command line maps designators to STEP paths relative to the manifest, e.g.
{"U1":{"step":"models/U1.step","rotation":[0,0,90],"offset":[0.25,0,-0.1]}}.
An explicit source anchor overrides the rotated XY centre / lowest Z convention.
"""
import argparse
from collections import Counter
import json
from math import atan2, degrees, dist, isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

import cadquery as cq
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib

from .board import BOTTOM, TOP, read_geometry
from .geometry import closed_rings, inside


def polygon_wire(points):
    return cq.Wire.makePolygon([(x, y, 0) for x, y in points], close=True)


def profile_wire(shape):
    """Exact circular, capsule and polygonal drill/copper profiles in board coordinates."""
    pts, r = shape.points, shape.radius
    if len(pts) == 1:
        return cq.Wire.makeCircle(r, (*pts[0], 0), (0, 0, 1))
    if len(pts) == 2:
        (x, y), (u, v) = pts
        angle = degrees(atan2(v-y, u-x))
        return cq.Workplane('XY').center((x+u)/2, (y+v)/2).slot2D(
            dist(pts[0], pts[1])+2*r, 2*r, angle).val()
    wire = polygon_wire(pts)
    if r:
        wire, = wire.offset2D(r)
    return wire


def substrate(board, thickness):
    """Extrude all outer islands and nested cutouts, then open every physical drill and via."""
    if not isfinite(thickness) or thickness <= 0:
        raise ValueError("board thickness must be a positive finite value")
    rings = closed_rings(board.outline_paths, .0001)
    if not rings:
        raise ValueError("board has no closed outline")
    parents = [set(j for j, outer in enumerate(rings) if i != j and inside(ring[0], outer))
               for i, ring in enumerate(rings)]
    cutouts = {i: [polygon_wire(rings[j][:-1]) for j in range(len(rings)) if parents[j] == group | {i}]
               for i, group in enumerate(parents) if len(group) % 2 == 0}
    exceptional = []
    for drill in board.drills:
        wire = profile_wire(drill.opening)
        # Inner wires must be strictly inside solid material. Castellation, overlap and
        # other boundary cases use a solid boolean, preserving the actual edge shape.
        if drill.opening.edge_clearance(rings) > .0001:
            island = max((i for i in cutouts if inside(drill.center, rings[i])),
                         key=lambda i: len(parents[i]))
            cutouts[island].append(wire)
        else:
            exceptional.append(cq.Solid.extrudeLinear(wire, [], (0, 0, -thickness)))
    solids = []
    for i, holes in cutouts.items():
        outer = polygon_wire(rings[i][:-1])
        solid = cq.Solid.extrudeLinear(outer, holes, (0, 0, -thickness))
        if not solid.isValid():
            solid = cq.Solid.extrudeLinear(outer, [], (0, 0, -thickness)).cut(
                *(cq.Solid.extrudeLinear(h, [], (0, 0, -thickness)) for h in holes))
        solids.append(solid)
    shape = solids[0] if len(solids) == 1 else cq.Compound.makeCompound(solids)
    if exceptional:
        shape = shape.cut(*exceptional)
    if not shape.isValid() or not shape.Solids():
        raise ValueError("native board contours and drill profiles did not form a valid solid")
    return shape


def placement(center, angle, side, thickness):
    """Same XY transform as board._Placement; bottom also reverses the local Z axis."""
    if side not in (TOP, BOTTOM):
        raise ValueError(f"unknown placement side {side}")
    base = cq.Location((*center, -thickness if side == BOTTOM else 0), (0, 0, 1), angle)
    if side == BOTTOM:
        base = base * cq.Location((0, 0, 0), (1, 0, 0), 180)
    return base


def align_step(shape, rotation=(0, 0, 0), offset=(0, 0, 0), anchor=None):
    """Map a source STEP to footprint-local coordinates; rotate X, Y, then Z, in degrees."""
    if anchor is not None:
        shape = shape.translate(tuple(-v for v in anchor))
    for axis, angle in zip(((1, 0, 0), (0, 1, 0), (0, 0, 1)), rotation, strict=True):
        if angle:
            shape = shape.rotate((0, 0, 0), axis, angle)
    if anchor is None:
        bounds = shape.BoundingBox()
        shape = shape.translate((-(bounds.xmin+bounds.xmax)/2, -(bounds.ymin+bounds.ymax)/2, -bounds.zmin))
    return shape.translate(tuple(offset))


def _bounds(shape):
    # Shape.BoundingBox() can use the tessellated viewer cache, which overstates
    # curved extents. Compare the underlying B-reps on both sides of the STEP.
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape.wrapped, box, False, False)
    return box.Get()


def export_verified(scene, path):
    """Reopen the STEP with OpenCascade and verify each occurrence's solids and world bounds."""
    with TemporaryDirectory(dir=path.parent) as d:
        target = Path(d) / path.name
        scene.export(str(target))
        opened = cq.Assembly.importStep(str(target))
        expected = {name: (shape, loc) for shape, name, loc, _ in scene}
        actual = {name: (shape, loc) for shape, name, loc, _ in opened}
        if expected.keys() != actual.keys():
            raise ValueError(f"STEP occurrences differ: {sorted(expected.keys() ^ actual.keys())}")
        measurements = {}
        def measure(shape, loc):
            origin, angles = loc.toTuple()
            key = shape, angles
            if key not in measurements:
                bounds = _bounds(shape.moved(loc))
                # Translation is checked per occurrence below. Removing it lets
                # identical rotated resistor/IC shapes share an exact B-rep measurement.
                measurements[key] = (len(shape.Solids()),tuple(v-origin[i%3] for i,v in enumerate(bounds)))
            return measurements[key]
        for name, (shape, loc) in expected.items():
            other, otherloc = actual[name]
            # Three points distinguish a wrong rotation even on a symmetric component.
            for point in ((0, 0, 0), (1, 0, 0), (0, 1, 0)):
                v = cq.Vertex.makeVertex(*point)
                if dist(v.moved(loc).toTuple(), v.moved(otherloc).toTuple()) > 1e-4:
                    raise ValueError(f"STEP placement mismatch: {name}")
            count, bounds = measure(shape,loc)
            othercount, otherbounds = measure(other,otherloc)
            if count != othercount or any(abs(a-b) > .01 for a,b in zip(bounds,otherbounds)):
                raise ValueError(f"STEP geometry mismatch: {name}")
        target.replace(path)
    return len(actual)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path)
    parser.add_argument('--board', required=True)
    parser.add_argument('--thickness', required=True, type=float, help='millimetres')
    parser.add_argument('--out', required=True, type=Path, help='output STEP path')
    parser.add_argument('--models', type=Path, help='optional designator-to-STEP JSON manifest')
    args = parser.parse_args(argv)
    board = read_geometry(args.project, args.board)
    scene = cq.Assembly(name=board.name + '_assembly')
    scene.add(substrate(board, args.thickness), name='PCB', color=cq.Color('seagreen'))
    manifest = json.loads(args.models.read_text('utf-8-sig')) if args.models else {}
    placed = {c.ref: c for c in board.components}
    unknown = sorted(manifest.keys() - placed.keys())
    if unknown:
        parser.error('model references absent from saved board: ' + ', '.join(unknown))
    for ref, spec in manifest.items():
        part = placed[ref]
        source = args.models.parent / spec['step']
        shape = cq.importers.importStep(str(source)).val()
        if not shape.Solids():
            raise ValueError(f"{ref}: model has no solids")
        local = align_step(shape, spec.get('rotation', (0, 0, 0)), spec.get('offset', (0, 0, 0)), spec.get('anchor'))
        scene.add(local, name=ref, loc=placement(part.center, part.angle, part.side, args.thickness))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    count = export_verified(scene, args.out)
    print(json.dumps({'board': board.name, 'occurrences_reopened': count,
                      'drills': Counter(d.kind for d in board.drills),
                      'missing': sorted(placed.keys()-manifest.keys())}, ensure_ascii=False))


if __name__ == '__main__':
    main()
