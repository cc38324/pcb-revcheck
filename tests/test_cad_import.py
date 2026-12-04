import json
import tempfile
import unittest
from pathlib import Path

from pcb_revcheck.board import read_geometry
from pcb_revcheck.cad import map_layers, read_drawing, select_geometry
from pcb_revcheck.cad_import import import_geometry
from pcb_revcheck.eda import InputError, read_documents, read_pcb
from pcb_revcheck.geometry import closed_rings, extent
from pcb_fixture import PCB_ID, head, net, outline, pad, place, rec, rect
from test_cad import CAD_SAMPLE, DEFAULT_LAYERS, HAS_CAD
from test_revcheck import run_cli


@unittest.skipUnless(HAS_CAD, "requires the optional cad extra")
class CadImportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        drawing = read_drawing(CAD_SAMPLE, None, None)
        self.geom = select_geometry(drawing, map_layers(drawing, DEFAULT_LAYERS, explicit=False), 0.01)

    def pcb(self, content):
        p = self.root / "input.epcb2"
        p.write_text(content, encoding="utf-8")
        return p

    def test_writes_layer_11_board_and_two_drill_types_without_touching_original(self):
        source = self.pcb(head("PCB") + outline(0, 0, 30, 20))
        before = source.read_bytes()
        out = self.root / "result.epcb2"
        result = run_cli("cad", "import", CAD_SAMPLE, source, "--replace-outline", "--output", out,
                         "--pth-annular-mm", "0.4", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual((report["outline_rings_written"], report["outline_records_replaced"]), (2, 1))
        self.assertEqual((report["pth_written"], report["npth_written"]), (1, 1))
        self.assertEqual(source.read_bytes(), before)
        model = read_geometry(out)
        rings = closed_rings(model.outline_paths, 0.0001)
        self.assertEqual(len(rings), 2)
        for got, want in zip(extent(rings[0]), [0, 0, 40, 30]):
            self.assertAlmostEqual(got, want, places=7)
        by_kind = {d.kind: d for d in model.drills}
        self.assertEqual(by_kind.keys(), {"PTH", "NPTH"})
        self.assertAlmostEqual(by_kind["PTH"].width, 3.2, places=7)
        self.assertAlmostEqual(by_kind["PTH"].copper[0].radius - by_kind["PTH"].opening.radius, 0.4, places=7)
        self.assertAlmostEqual(by_kind["NPTH"].width, 3.0, places=7)
        self.assertEqual(by_kind["NPTH"].copper, ())
        self.assertEqual(run_cli("dfm", out, "--json").returncode, 0)

    def test_project_copy_preserves_netlist_and_libraries_and_syncs_index(self):
        project = self.root / "project"
        (project / "pcb").mkdir(parents=True)
        (project / "sch").mkdir()
        (project / ".git").mkdir()
        (project / ".git" / "config").write_text("private")
        sch = project / "sch" / "Schematic.esch2"
        sch.write_bytes(b"unchanged schematic")
        source = project / "demo.eprj3"
        source.write_text(json.dumps({"profile": {"pcbs": {PCB_ID: {"title": "PCB1", "version": "5"}}}}),
                          encoding="utf-8")
        old_index = source.read_bytes()
        board = project / "pcb/PCB1.epcb2"
        library = head("FOOTPRINT", "fp") + rec("PAD", 2, "local-pad", pad())
        board.write_text(
            head("PCB") + outline(0, 0, 30, 20)
            + place("r", "R1", "fp", 11, 9) + net(4, "r", "1", "local-pad", "GND")
            + rec("POUR", 30, "defined", {"netName": "GND", "layerId": 1, "path": rect(8, 7, 6, 6)})
            + rec("POURED", 31, json.dumps(["POURED", "defined"]), {"pourFill": []})
            + library.rstrip("|\n"),
            encoding="utf-8",
        )
        old_board = board.read_bytes()
        output = self.root / "new project"
        result = import_geometry(self.geom, source, output, replace_outline=True)
        self.assertEqual(result.pour_caches_cleared, 1)
        self.assertEqual(read_pcb(project).nets, read_pcb(output).nets)
        pcb, docs = read_documents(Path(result.pcb).read_text(encoding="utf-8"), Path(result.pcb))
        self.assertEqual([r.id for r in pcb.active("POUR")], ["defined"])
        self.assertEqual(list(pcb.active("POURED")), [])
        self.assertIn("local-pad", docs["FOOTPRINT", "fp"].records)
        self.assertEqual((output / "sch" / sch.name).read_bytes(), sch.read_bytes())
        self.assertFalse((output / ".git").exists())
        self.assertEqual(source.read_bytes(), old_index)
        self.assertEqual(board.read_bytes(), old_board)
        header = json.loads(Path(result.pcb).read_text(encoding="utf-8").splitlines()[0].split("||")[1][:-1])
        index = json.loads(Path(result.eprj3).read_text(encoding="utf-8"))
        self.assertEqual(header["updateTime"], index["profile"]["pcbs"][PCB_ID]["updateTime"])
        self.assertEqual(header["version"], index["profile"]["pcbs"][PCB_ID]["version"])
        self.assertGreater(header["updateTime"], 5)

    def test_existing_outline_requires_replace_and_output_cannot_be_overwritten(self):
        source = self.pcb(head("PCB") + outline())
        out = self.root / "result.epcb2"
        with self.assertRaisesRegex(InputError, "--replace-outline"):
            import_geometry(self.geom, source, out)
        self.assertFalse(out.exists())
        out.write_bytes(b"existing file")
        with self.assertRaisesRegex(InputError, "输出路径已存在"):
            import_geometry(self.geom, source, out, replace_outline=True)
        self.assertEqual(out.read_bytes(), b"existing file")

    def test_matching_holes_reuse_but_wrong_plating_or_overlapping_drills_fail(self):
        start = head("PCB") + outline(0, 0, 40, 30)
        hole = pad("MH1", 5, 5, 4, 4, 3.2)
        source = self.pcb(start + rec("PAD", 9, "matches", hole))
        out = self.root / "addition.epcb2"
        holes_only = type(self.geom)((), self.geom.holes)
        count = import_geometry(holes_only, source, out)
        self.assertEqual((count.pth_written, count.npth_written, count.holes_reused), (0, 1, ("MH1",)))
        self.assertEqual(len(read_geometry(out).drills), 2)
        hole["plated"] = False
        self.pcb(start + rec("PAD", 9, "conflicts", hole))
        bad = self.root / "conflict.epcb2"
        with self.assertRaisesRegex(InputError, "冲突.*金属化"):
            import_geometry(holes_only, source, bad)
        self.assertFalse(bad.exists())

    def test_only_holes_requires_board_and_copper_annulus_must_fit(self):
        source = self.pcb(head("PCB"))
        out = self.root / "bad.epcb2"
        with self.assertRaisesRegex(InputError, "需要原 PCB 已有闭合板框"):
            import_geometry(type(self.geom)((), self.geom.holes), source, out)
        self.assertFalse(out.exists())
        with self.assertRaisesRegex(InputError, "铜焊环越过"):
            import_geometry(self.geom, source, out, pth_annular_mm=4)
        self.assertFalse(out.exists())

    def test_output_cannot_be_nested_in_the_input_project(self):
        project = self.root / "active"
        (project / "pcb").mkdir(parents=True)
        (project / "pcb/PCB1.epcb2").write_text(head("PCB"), encoding="utf-8")
        (project / "demo.eprj3").write_text("{}", encoding="utf-8")
        target = project / "my-copy"
        with self.assertRaisesRegex(InputError, "不能位于输入工程目录内"):
            import_geometry(self.geom, project, target)
        self.assertFalse(target.exists())
