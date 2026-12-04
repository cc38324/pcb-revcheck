import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from xml.etree import ElementTree

from pcb_revcheck.cad import DEFAULT_JOIN_MM, map_layers, read_drawing, select_geometry
from pcb_revcheck.eda import InputError
from test_revcheck import ROOT, run_cli

HAS_CAD = importlib.util.find_spec("ezdxf") is not None
CAD_SAMPLE = ROOT / "tests/fixtures/cad/mechanical.dxf"
DEFAULT_LAYERS = {"OUTLINE": None, "PTH": None, "NPTH": None}


@unittest.skipUnless(HAS_CAD, "requires the optional cad extra")
class CadTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)

    def drawing(self, build, units=4):
        import ezdxf

        doc = ezdxf.new("R2000", units=units)
        build(doc)
        path = self.out / "test with spaces.dxf"
        doc.saveas(path)
        return path

    def test_inspection_reports_selected_holes_and_generates_svg(self):
        source = CAD_SAMPLE.read_bytes()
        svg = self.out / "preview.svg"
        result = run_cli("cad", "inspect", CAD_SAMPLE, "--svg", svg, "--show-all", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["bounds_mm"], [0, 0, 40, 30])
        self.assertEqual(report["outline_rings"], 2)
        self.assertEqual([(h["kind"], h["diameter_mm"]) for h in report["holes"]], [("PTH", 3.2), ("NPTH", 3)])
        groups = ElementTree.parse(svg).getroot().findall("{http://www.w3.org/2000/svg}g")
        self.assertCountEqual([g.attrib["class"] for g in groups], ["drawing", "OUTLINE", "OUTLINE", "PTH", "NPTH"])
        self.assertEqual(CAD_SAMPLE.read_bytes(), source)

    def test_units_and_nested_blocks_with_layer_zero_inheritance(self):
        def build(doc):
            hole = doc.blocks.new("hole")
            hole.add_circle((0, 1), 0.1)
            nested = doc.blocks.new("inner")
            nested.add_blockref("hole", (0, 0))
            doc.modelspace().add_blockref("inner", (2, 3), {"layer": "Mechanical-Holes", "rotation": 90})

        source = self.drawing(build, units=1)
        draw = read_drawing(source, None, None).transformed(90, (10, 10))
        chosen = map_layers(draw, {**DEFAULT_LAYERS, "PTH": ["mechanical-holes"]}, explicit=True)
        hole, = select_geometry(draw, chosen, DEFAULT_JOIN_MM).holes
        self.assertEqual(hole.kind, "PTH")
        self.assertAlmostEqual(hole.circle.center_mm[0], -66.2)
        self.assertAlmostEqual(hole.circle.center_mm[1], 35.4)
        self.assertAlmostEqual(hole.circle.diameter_mm, 5.08)

    def test_unitless_requires_explicit_units_and_unknown_plating_is_not_guessed(self):
        source = self.drawing(lambda d: d.modelspace().add_circle((5, 5), 2, dxfattribs={"layer": "DRILL"}), units=0)
        bad = run_cli("cad", "inspect", source, "--json")
        self.assertEqual(bad.returncode, 2)
        self.assertIn("--units", bad.stderr)
        result = run_cli("cad", "inspect", source, "--units", "mm", "--json")
        data = json.loads(result.stdout)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(data["holes"], [])
        self.assertEqual(data["unmapped_circles"], 1)

    def test_bulged_polyline_and_reversed_lines_join(self):
        def build(doc):
            ms = doc.modelspace()
            layer = {"layer": "Board Edge"}
            ms.add_lwpolyline([(0, 0, 0), (10, 0, -1), (10, 8, 0), (0, 8, 0)], format="xyb", dxfattribs=layer)
            ms.add_line((0, 0), (0, 8.004), dxfattribs=layer)

        drawing = read_drawing(self.drawing(build), None, None)
        layers = map_layers(drawing, DEFAULT_LAYERS, explicit=False)
        mechanical = select_geometry(drawing, layers, DEFAULT_JOIN_MM)
        self.assertEqual(len(mechanical.rings), 1)
        self.assertLess(min(p[0] for p in mechanical.rings[0]), 0.0001)
        self.assertGreaterEqual(len(mechanical.rings[0]), 20)
        with self.assertRaisesRegex(InputError, "未闭合"):
            select_geometry(drawing, layers, 0.001)

    def test_selected_hole_geometry_and_conflicting_layers_are_rejected(self):
        source = self.drawing(lambda d: d.modelspace().add_line((0, 0), (1, 1), dxfattribs={"layer": "PTH"}))
        result = run_cli("cad", "inspect", source, "--json")
        self.assertEqual(result.returncode, 1)
        self.assertIn("不是 CIRCLE", json.loads(result.stdout)["error"])
        conflict = run_cli("cad", "inspect", source, "--pth-layer", "PTH", "--npth-layer", "pth")
        self.assertEqual(conflict.returncode, 2)
        self.assertIn("同时指定", conflict.stderr)

    def test_unsupported_nonplanar_geometry_in_selected_layer_is_reported(self):
        source = self.drawing(lambda d: d.modelspace().add_line((0, 0, 0), (1, 0, 1), dxfattribs={"layer": "OUTLINE"}))
        result = run_cli("cad", "inspect", source, "--json")
        self.assertEqual(result.returncode, 1)
        data = json.loads(result.stdout)
        self.assertIn("平面几何", data["unsupported"][0]["message"])

    def test_crossed_and_multiple_outlines_are_rejected(self):
        for polygons, error in (
            ([[(0, 0), (4, 4), (0, 4), (4, 0)]], "自交"),
            ([[(0, 0), (4, 0), (4, 4), (0, 4)], [(8, 0), (9, 0), (9, 1), (8, 1)]], "多个外框"),
        ):
            with self.subTest(error=error):
                def build(doc):
                    for points in polygons:
                        doc.modelspace().add_lwpolyline(points, close=True, dxfattribs={"layer": "OUTLINE"})

                result = run_cli("cad", "inspect", self.drawing(build), "--json")
                self.assertEqual(result.returncode, 1)
                self.assertIn(error, json.loads(result.stdout)["error"])

    def test_dwg_missing_converter_has_an_actionable_error(self):
        source = self.out / "drawing.dwg"
        source.write_bytes(b"AC1015")
        result = run_cli("cad", "inspect", source, "--dwg-converter", self.out / "missing")
        self.assertEqual(result.returncode, 2)
        self.assertIn("dwg2dxf", result.stderr)

    @unittest.skipUnless(os.environ.get("PCB_REVCHECK_DWG2DXF"), "requires LibreDWG for DWG round trip")
    def test_real_dwg_round_trip(self):
        converter = Path(os.environ["PCB_REVCHECK_DWG2DXF"]).resolve()
        encoder = converter.with_name("dxf2dwg" + converter.suffix)
        dwg = self.out / "机械 图.dwg"
        # Some Windows releases accept only ASCII argv, even though pcb-revcheck can read Unicode paths.
        output = self.out / "generated.dwg"
        def build(doc):
            for layer in ("OUTLINE", "NPTH"):
                doc.layers.new(layer)
            doc.modelspace().add_lwpolyline([(0, 0), (40, 0), (40, 30), (0, 30)], close=True,
                                           dxfattribs={"layer": "OUTLINE"})
            doc.modelspace().add_circle((35, 25), 1.5, dxfattribs={"layer": "NPTH"})

        source = self.drawing(build)
        built = subprocess.run([encoder, "--as", "r2000", "-o", output, source],
                               capture_output=True, timeout=25)
        self.assertEqual(built.returncode, 0, built.stderr)
        dwg.write_bytes(output.read_bytes())
        result = run_cli("cad", "inspect", dwg, "--dwg-converter", converter, "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["reader"], "LibreDWG + ezdxf")
        self.assertEqual(data["bounds_mm"], [0, 0, 40, 30])
        self.assertEqual(data["holes"][0]["diameter_mm"], 3)
