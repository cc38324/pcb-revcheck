import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills/easyeda-hardware-design"
sys.path.insert(0, str(SKILL / "scripts"))

from evidence import prepare
from land_pattern import align, compare, compile_footprint, evidence, read_kicad
from netlist import bind, design_data, differences, load


class ReferenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def src(self, name, content):
        p = self.root / name
        p.write_text(content, encoding="utf-8")
        return p

    def test_four_export_formats_and_provenance_match_the_enet(self):
        enet = self.src("reference.enet", json.dumps({"version": "2.0.0", "components": {
            "gge1": {"props": {"Designator": "J-1", "Value": "2 pin", "Manufacturer Part": "M-PN"},
                     "pinInfoMap": {"e1": {"number": "P-1", "net": "DATA"}, "e2": {"number": "2", "net": ""}}},
            "gge2": {"props": {"Designator": "R1"},
                     "pinInfoMap": {"1": {"net": "DATA"}, "2": {"net": "GND"}}},
        }}))
        source = load(enet)
        self.assertEqual(source.parts["J-1"]["mpn"], "M-PN")
        self.assertIsNone(source.pins["J-1", "2"][0])
        self.assertIn("gge1.pinInfoMap.e1", source.pins["J-1", "P-1"][1])
        variants = {
            "source.csv": "Net,Designator,Pin,Pin Name\nDATA,J-1,P-1,A\nDATA,R1,1,\nGND,R1,2,\n",
            "source.net": "[\nJ-1\nHDR\n2 pin\n]\n[\nR1\n0603\nR\n]\n(\nDATA\nJ-1-P-1\nR1-1\n)\n(\nGND\nR1-2\n)\n",
            "kicad.net": '''( export (components (comp (ref "J-1")) (comp (ref R1)))
                (nets (net (code 1) (name DATA) (node (ref "J-1") (pin "P-1")) (node (ref R1) (pin 1)))
                      (net (code 2) (name GND) (node (ref R1) (pin 2)))))''',
            "kicad.xml": '''<export><components><comp ref="J-1"/><comp ref="R1"/></components><nets>
                <net name="DATA"><node ref="J-1" pin="P-1"/><node ref="R1" pin="1"/></net>
                <net name="GND"><node ref="R1" pin="2"/></net></nets></export>''',
        }
        for name, text in variants.items():
            with self.subTest(name=name):
                self.assertTrue(differences(source, load(self.src(name, text)))["ok"])

    def test_detects_different_assignments_and_path_ambiguity(self):
        with self.assertRaisesRegex(ValueError, "冲突"):
            load(self.src("conflict.csv", "Net,Designator,Pin\nDATA,U1,1\nGND,U1,1\n"))
        with self.assertRaisesRegex(ValueError, "无歧义"):
            load(self.src("ambiguous.net", "[\nJ\n]\n[\nJ-A\n]\n(\nDATA\nJ-A-1\n)\n"))
        expected = load(self.src("one.csv", "Net,Designator,Pin\nA,U1,1\n"))
        actual = load(self.src("two.csv", "Net,Designator,Pin\nB,U1,1\nA,U1,2\n"))
        report = differences(expected, actual)
        self.assertFalse(report["ok"])
        self.assertEqual(len(report["changes"]), 2)

    def test_binding_requires_evidence_and_does_not_guess_nc_or_cross_block_signal(self):
        template = design_data(SKILL / "assets/ne555-design.toml")
        ref = load(SKILL / "assets/ne555-reference.json")
        doc, report = bind(template, ref)
        self.assertEqual(doc["parts"][2]["nets"]["6"], "TIMING")
        self.assertEqual(set(report["cross_block_nets"]["OUT"]), {"OSC", "OUT"})
        self.assertEqual(doc["parts"][2]["nc"], ["5"])
        self.assertNotIn("nets", template["parts"][2])
        template["parts"][2]["nc"] = []
        with self.assertRaisesRegex(ValueError, "确认是 NC"):
            bind(template, ref)
        ref.unresolved = [{"ref": "U1", "region": "crossing A"}]
        with self.assertRaisesRegex(ValueError, "项待确认"):
            bind(template, ref)
        bad = {"schema": "reviewed-pin-net/v1", "source": "crop", "unresolved": [],
               "pins": [{"ref": "U1", "pin": "1", "net": "GND", "evidence": ""}]}
        with self.assertRaisesRegex(ValueError, "来源"):
            load(self.src("missing-evidence.json", json.dumps(bad)))

    @unittest.skipUnless(importlib.util.find_spec("pymupdf") and importlib.util.find_spec("PIL"), "PDF extra missing")
    def test_pdf_word_coordinates_raster_crop_and_read_only_original(self):
        import pymupdf

        source = self.root / "source.pdf"
        with pymupdf.open() as doc:
            page = doc.new_page(width=200, height=100)
            page.insert_text((40, 50), "U1 VCC")
            page.set_rotation(90)
            doc.new_page()
            doc.save(source)
        initial = source.read_bytes()
        pdf = prepare(source, self.root / "evidence", pages="1-2", dpi=144)
        first, other = pdf["pages"]
        self.assertTrue(other["raster_review_needed"])
        self.assertEqual(first["page"], 1)
        word = json.loads((self.root / "evidence" / first["words"]).read_text(encoding="utf-8"))[0]
        self.assertEqual(word["text"], "U1")
        self.assertGreater(word["box_pt"][1], 30)
        image = self.root / "evidence" / first["image"]
        crop = prepare(image, self.root / "crop", crop=(10, 5, 30, 35))
        self.assertEqual(tuple(crop["image_size_px"]), (20, 30))
        self.assertEqual(source.read_bytes(), initial)


class FootprintTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = SKILL / "assets/ne555-land-pattern.json"

    def test_pins_and_dimensions_from_selected_land_pattern(self):
        src, measured, body, silk = evidence(self.path)
        built = compile_footprint(src, measured, body, silk)
        self.assertEqual(built["pads"][0], ["1", -1.905, -2.7, 0.6, 1.55])
        self.assertEqual(built["pads"][7], ["8", -1.905, 2.7, 0.6, 1.55])
        self.assertEqual(len(built["patch"]), 8)
        self.assertAlmostEqual(built["patch"]["1"]["defaultPad"]["radius"] * 0.0254, 0.05)
        self.assertTrue(built["silk"])

    def test_bottom_view_requires_explicit_mirror(self):
        original = json.loads(self.path.read_text(encoding="utf-8"))
        rows = original["pads"]
        for p in rows:
            p["at"][0] *= -1
        original["view"] = "bottom"
        target = self.root / "bottom.json"
        for mirror in (None, "x"):
            original["mirror"] = mirror
            target.write_text(json.dumps(original), encoding="utf-8")
            if mirror is None:
                with self.assertRaisesRegex(ValueError, "镜像"):
                    evidence(target)
            else:
                self.assertEqual(evidence(self.path)[1], evidence(target)[1])

    def test_real_shape_comparison_and_explicit_kicad_alignment(self):
        ref, expected, _, _ = evidence(self.path)
        source = self.root / "fixture.kicad_mod"
        # The input uses the source drawing's top view with screen Y down.
        source.write_text('(footprint "Demo" ' + " ".join(
            f'(pad "{p["pin"]}" smd roundrect (at {p["at"][0]} {-p["at"][1]}) (size 1.55 0.6) '
            f'(layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio {0.05 / 0.6}))' for p in ref["pads"]
        ) + ")", encoding="utf-8")
        self.assertFalse(compare(expected, read_kicad(source), 0.02)["ok"])
        report = compare(expected, align(read_kicad(source), 90, (0, 0)), 0.02)
        self.assertTrue(report["ok"])
        self.assertEqual(report["checked_pads"], 8)
