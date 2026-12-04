import json
import tempfile
import unittest
from pathlib import Path

from pcb_revcheck.board import read_geometry
from pcb_revcheck.eda import InputError
from pcb_revcheck.geometry import Shape, closed_rings, eda_paths
from pcb_fixture import MILS, attr, head, net, outline, pad, place, rec


class BoardTests(unittest.TestCase):
    def read(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "PCB1.epcb2"
            p.write_text(text, encoding="utf-8")
            return read_geometry(p)

    def test_footprint_anchor_bottom_mirror_rotation_and_offset_slot(self):
        hole = {"holeType": "SLOT", "width": 1.6 / MILS, "height": 0.6 / MILS}
        text = (head("FOOTPRINT", "fp")
                + rec("CANVAS", 1, "CANVAS", {"originX": 1 / MILS, "originY": 2 / MILS})
                + rec("PAD", 3, "pin", pad(x=4, y=4, width=2, height=2, layer=12,
                                          hole=hole, padOffsetX=0.5 / MILS, relativeAngle=90))
                + head("PCB") + place("u", "U1", "fp", 10, 20, 90, 2)
                + net(5, "u", "1", "pin", "GND") + outline())
        board = self.read(text)
        physical = board.pads[0]
        self.assertEqual(physical.label, "U1.1")
        self.assertEqual(physical.center, (12.0, 23.0))
        self.assertEqual(physical.net, "GND")
        self.assertEqual(physical.drill.kind, "PTH")
        self.assertEqual(physical.drill.center, (12.0, 23.5))
        for actual, expected in zip(physical.drill.opening.bounds(), (11.2, 23.2, 12.8, 23.8)):
            self.assertAlmostEqual(actual, expected)
        self.assertEqual(len(closed_rings(board.outline_paths, 0.001)), 1)

    def test_device_attribute_fallback_and_zero_size_is_smd(self):
        dev = {"attrs": {"DeviceName": json.dumps({"uuid": "device"})}, "x": 0, "y": 0, "layerId": 2}
        text = (head("PCB") + rec("COMPONENT", 1, "r", dev) + attr(2, "r", "Designator", "R1")
                + head("DEVICE", "device") + rec("META", 1, "META", {"attributes": {"Footprint": "fp"}})
                + head("FOOTPRINT", "fp") + rec("PAD", 1, "pin", pad(hole={"holeType": "ROUND", "width": 0, "height": 0})))
        p, = self.read(text).pads
        self.assertEqual(p.layer, 2)
        self.assertIsNone(p.drill)

    def test_missing_footprint_cannot_pass_geometry_checks(self):
        with self.assertRaisesRegex(InputError, "U1 找不到内嵌封装"):
            self.read(head("PCB") + place("u", "U1", "missing", 0, 0))

    def test_empty_body_tombstone_and_document_boundaries(self):
        text = (head("PCB") + rec("PAD", 1, "x", pad())
                + head("FOOTPRINT", "fp") + rec("PAD", 30, "x", pad())
                + head("PCB", client="new") + rec("PAD", 15, "x", None))
        self.assertFalse(self.read(text).pads)

    def test_round_holes_are_kept_separate_from_electrical_vias(self):
        text = (head("PCB") + rec("PAD", 1, "standalone", pad(drill=1.2, plated=True))
                + rec("FILL", 2, "hole", {"layerId": 12, "path": [["CIRCLE", 100, 100, 30]]})
                + rec("VIA", 3, "via", {"centerX": 5, "centerY": 5, "holeDiameter": 30, "viaDiameter": 50}))
        board = self.read(text)
        self.assertCountEqual([d.kind for d in board.drills], ["PTH", "NPTH", "VIA"])

    def test_footprint_mechanical_fill_follows_instance_placement(self):
        text = (head("FOOTPRINT", "fp")
                + rec("FILL", 1, "locating-hole", {"layerId": 12, "path": [["CIRCLE", 100, 100, 30]]})
                + head("PCB") + place("u", "J1", "fp", 5, 5, 90, 2))
        drill, = self.read(text).drills
        self.assertEqual(drill.kind, "NPTH")
        self.assertEqual(drill.label, "J1 NPTH locating-hole/1")
        self.assertAlmostEqual(drill.center[0], 7.54)
        self.assertAlmostEqual(drill.center[1], 7.54)


class GeometryTests(unittest.TestCase):
    def test_arc_and_cutout_edge_distance(self):
        paths = eda_paths([[0, 0, "L", 100, 0, "ARC", 180, 100, 100, "L", 0, 100, 0, 0],
                           ["CIRCLE", 50, 50, 10]])
        rings = closed_rings(paths, 0.0001)
        self.assertGreater(max(x for x, _ in rings[0]), 3.80)
        self.assertLess(Shape(((1.27, 1.27),), 0.05).edge_clearance(rings), 0)

    def test_accepts_reversed_segments_but_rejects_open_and_crossed(self):
        edges = (((0, 0), (2, 0)), ((2, 2), (2, 0)), ((0, 2), (2, 2)), ((0, 0), (0, 2)))
        rings = closed_rings(edges, 0.001)
        self.assertEqual(len(rings[0]), 5)
        with self.assertRaisesRegex(ValueError, "未闭合"):
            closed_rings(edges[:-1], 0.001)
        with self.assertRaisesRegex(ValueError, "自交"):
            closed_rings((((0, 0), (2, 2), (0, 2), (2, 0), (0, 0)),), 0.001)
