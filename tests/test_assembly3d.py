import importlib.util
from math import pi
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from pcb_revcheck.board import Drill
from pcb_revcheck.geometry import Shape


@unittest.skipUnless(importlib.util.find_spec("cadquery"), "optional assembly extra required")
class AssemblyTests(unittest.TestCase):
    def test_cutout_island_round_and_slotted_drills(self):
        from pcb_revcheck.assembly3d import substrate
        def square(lo, hi):
            return ((lo,lo),(lo,hi),(hi,hi),(hi,lo),(lo,lo))
        board = SimpleNamespace(outline_paths=(square(0,20), square(5,15), square(8,12)),
            drills=[Drill('via','VIA',(2,2),Shape(((2,2),),.5),1),
                    Drill('slot','PTH',(10,10),Shape(((9.5,10),(10.5,10)),.3),.6)])
        s = substrate(board, 1.6)
        self.assertEqual(len(s.Solids()),2)
        self.assertAlmostEqual(s.Volume(), (400-100+16-pi*.25-.6-pi*.09)*1.6, places=6)

    def test_source_datum_and_bottom_placement_survive_step_readback(self):
        import cadquery as cq
        from pcb_revcheck.assembly3d import align_step, export_verified, placement
        source = cq.Solid.makeBox(1,2,3,(4,5,6))
        local = align_step(source,rotation=(90,0,90),offset=(1,2,-.2),anchor=(4,5,6))
        part = placement((10,20),90,2,1.6)
        check = cq.Vertex.makeVertex(1,2,-.2).moved(part)
        for value, expected in zip(check.toTuple(), (12,21,-1.4)):
            self.assertAlmostEqual(value,expected)
        scene = cq.Assembly(name="review")
        scene.add(local, name="U1", loc=part)
        scene.add(local, name="U2", loc=placement((37,-19),90,2,1.6))
        with TemporaryDirectory() as d:
            self.assertEqual(export_verified(scene,Path(d)/"review.step"),2)
