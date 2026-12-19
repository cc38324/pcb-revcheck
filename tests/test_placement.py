import json
import math
import tempfile
import unittest
from pathlib import Path

from pcb_revcheck.board import read_geometry
from pcb_revcheck.placement import Pair, Target, measure_pairs, offset, place_near
from pcb_fixture import head, net, pad, place, rec
from test_revcheck import run_cli


class PlacementTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.pcb = Path(root.name) / "board.epcb2"
        self.rules = Path(root.name) / "rules.json"

    def design(self, name="VCC", duplicate=False):
        text = head("FOOTPRINT", "fp") + rec("PAD", 1, "p", pad("1", 0, 1))
        if duplicate:
            text += rec("PAD", 2, "q", pad("1", 2, 1))
        text += (head("PCB") + place("a", "U1", "fp", 0, -1)
                 + place("b", "C1", "fp", 2, 4, angle=90, side=2, ticket=5)
                 + net(10, "a", "1", "p", "VCC") + net(11, "b", "1", "p", name))
        self.pcb.write_text(text, encoding="utf8")
        return read_geometry(self.pcb)

    def test_bottom_mirror_precedes_rotation(self):
        self.assertEqual(offset((1, 2), 90, 2), (2, 1))
        self.assertEqual(offset((1, 2), 90, 1), (-2, 1))
        got = place_near((1, 2), [Target((0, 1), (3, 4))], lambda _: True, side=2, angles=[90])
        self.assertEqual(got.center, (2, 4))
        self.assertEqual(got.bounds, (0, 3, 4, 5))
        row, = measure_pairs(self.design(), [Pair("U1.1", "C1.1", 5)])
        self.assertEqual(row["distance_mm"], 5)
        self.assertTrue(row["passed"])

    def test_clipped_search_matches_exhaustive_grid(self):
        def legal(rect):
            a, b, c, d = rect
            return a >= 0 and d <= 4 and (b >= 2 or c <= 2)

        targets = [Target((-1, 0), (1, 1), 3), Target((1, 0), (1, 3))]
        got = place_near((1, .5), targets, legal, step=.5, radius=6)

        def cost(x, y, angle):
            return sum(t.weight * math.dist((x+dx, y+dy), t.point)**2
                       for t in targets for dx, dy in [offset(t.pad, angle, 1)])

        best = min(cost(x/2, y/2, angle) for x in range(-12, 18) for y in range(-12, 20)
                   for angle in (0, 90, 180, 270)
                   for w, h in [(.5, 1) if angle % 180 else (1, .5)]
                   if legal((x/2-w, y/2-h, x/2+w, y/2+h)))
        self.assertTrue(legal(got.bounds))
        self.assertAlmostEqual(cost(*got.center, got.angle), best)

    def test_invalid_or_no_room(self):
        for t in ([], [Target((0, 0), (0, 0), 0)], [Target((0, 0), (math.nan, 0))]):
            with self.assertRaises(ValueError):
                place_near((1, 1), t, lambda _: True)
        with self.assertRaisesRegex(ValueError, "no legal"):
            place_near((1, 1), [Target((0, 0), (0, 0))], lambda _: False, radius=1)
        with self.assertRaises(ValueError):
            offset((1, 2), 45, 1)

    def test_ambiguous_pads_and_wrong_nets(self):
        rule = Pair("U1.1", "C1.1", 10)
        for board in (self.design(duplicate=True), self.design("GND"), self.design("")):
            with self.assertRaises(ValueError):
                measure_pairs(board, [rule])
        with self.assertRaises(ValueError):
            measure_pairs(self.design(), [Pair("X.1", "U1.1", 1)])

    def test_cli_and_readonly(self):
        self.design()
        original = self.pcb.read_bytes()
        for limit, rc in [(5, 0), (4.99, 1), (False, 2), (-1, 2), (math.nan, 2)]:
            self.rules.write_text(json.dumps([dict(source="U1.1", target="C1.1", max_mm=limit)]))
            result = run_cli("placement", self.pcb, "--rules", self.rules, "--json")
            self.assertEqual(result.returncode, rc, result.stderr)
            if rc < 2:
                self.assertEqual(json.loads(result.stdout)["passed"], not rc)
        self.rules.write_text("[]")
        self.assertEqual(run_cli("placement", self.pcb, "--rules", self.rules).returncode, 2)
        self.assertEqual(self.pcb.read_bytes(), original)
