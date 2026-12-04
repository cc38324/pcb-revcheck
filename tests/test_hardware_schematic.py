import hashlib
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from test_hardware_sources import SKILL

sys.path.insert(0, str(SKILL / "scripts"))
from schematic import build
from titleblock import CONTEST, _documents, stamp_copy


def row(kind, body, ticket=1, id_=None):
    header = {"type": kind, "ticket": ticket}
    if id_ is not None:
        header["id"] = id_
    return json.dumps(header) + "||" + json.dumps(body) + "|\n"


def page(uuid, x, label="Existing note"):
    frame = f"frame-{uuid}"
    return (
        row("DOCHEAD", {"docType": "SYMBOL", "uuid": frame})
        + row("META", {"title": "Drawing-Symbol_A4" if x == 460 else "Drawing-Symbol_A3"}, id_="META")
        + row("TABLE", {"startX": x, "startY": -190, "rotation": 0, "rowSizes": [20] * 7 + [40],
                        "colSizes": [100, 110, 50, 50, 100, 100, 190], "tableCell": [
                            {"id": "c", "value": "={Company}", "rowIndex": 7, "rowSpan": 1, "columnIndex": 4, "colSpan": 3},
                            {"id": "p", "value": "={@Project Name}", "rowIndex": 3, "rowSpan": 3, "columnIndex": 2, "colSpan": 5},
                            {"id": "n", "value": "={@Page No}", "rowIndex": 6, "rowSpan": 1, "columnIndex": 4, "colSpan": 3},
                        ]}, 2, "Table")
        + row("DOCHEAD", {"docType": "SCH_PAGE", "uuid": uuid, "version": "2", "updateTime": 2})
        + row("COMPONENT", {"x": 0, "y": 0, "rotation": 0}, 2, "frame")
        + row("ATTR", {"key": "Symbol", "value": frame, "parentId": "frame"}, 3, "symbol-meta")
        + row("TEXT", {"value": label, "zIndex": 20, "x": 10, "y": -300}, 4, "previous")
    )


class ContestTitleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.project = self.root / "project"
        self.sch = self.project / "sch/Schematic"
        self.sch.mkdir(parents=True)
        self.index = self.project / "demo.eprj3"
        self.index.write_text(json.dumps({"name": "本地项目", "profile": {"sheets": {
            "sheet-a": {"version": "2"}, "sheet-b": {"version": "2"},
        }}}), encoding="utf-8")
        self.a, self.b = self.sch / "A.esch2", self.sch / "B.esch2"
        self.a.write_text(page("sheet-a", x=460), encoding="utf-8")
        self.b.write_text(page("sheet-b", x=945), encoding="utf-8")
        (self.project / "pcb").mkdir()
        self.pcb = self.project / "pcb/PCB1.epcb2"
        self.pcb.write_bytes(b"board unchanged")

    def test_all_sheets_get_editable_stamps_and_preserve_page_cells_and_source(self):
        originals = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in (self.index, self.a, self.b, self.pcb)}
        output = self.root / "stamped"
        index, count, changed = stamp_copy(self.index, output)
        self.assertEqual((count, changed), (2, 2))
        manifest = json.loads(index.read_text(encoding="utf-8"))
        centers = {}
        for suffix, uuid in (("A", "sheet-a"), ("B", "sheet-b")):
            lines = (output / f"sch/Schematic/{suffix}.esch2").read_text(encoding="utf-8").splitlines()
            docs = _documents(lines)
            frame, p = docs["SYMBOL", f"frame-{uuid}"], docs["SCH_PAGE", uuid]
            self.assertEqual(p.head[-1][2]["version"], manifest["profile"]["sheets"][uuid]["version"])
            values = {v["value"]: v for _, v in p.rows("TEXT")}
            self.assertEqual(set(values), {"Existing note", "项目名称 本地项目", *CONTEST})
            centers[uuid] = values[CONTEST[0]]["x"]
            self.assertLess(values[CONTEST[0]]["y"], values[CONTEST[1]]["y"])
            self.assertEqual([c["value"] for c in frame.rows("TABLE")[0][1]["tableCell"]], ["", "", "={@Page No}"])
        self.assertEqual(centers["sheet-b"] - centers["sheet-a"], 485)
        self.assertEqual((output / "pcb/PCB1.epcb2").read_bytes(), b"board unchanged")
        self.assertEqual(originals, {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in originals})
        _, count, changed = stamp_copy(index, self.root / "stamped-again")
        self.assertEqual((count, changed), (2, 0))

    def test_no_partial_export_on_unrecognized_page_or_nesting(self):
        self.b.write_text(row("DOCHEAD", {"docType": "SCH_PAGE", "uuid": "sheet-b"}), encoding="utf-8")
        target = self.root / "failed"
        with self.assertRaisesRegex(ValueError, "原生 A4/A3"):
            stamp_copy(self.index, target)
        self.assertFalse(target.exists())
        with self.assertRaisesRegex(ValueError, "新目录"):
            stamp_copy(self.index, self.project / "sub")

    @unittest.skipUnless(os.environ.get("PCB_REVCHECK_TEST_EASYEDATOOL"), "requires the EasyEdaTool integration executable")
    def test_real_schematic_erc_netlist_and_pdf_render(self):
        output = self.root / "native"
        out = build(SKILL / "assets/ne555-design.toml", output, reference=SKILL / "assets/ne555-reference.json",
                    tool=os.environ["PCB_REVCHECK_TEST_EASYEDATOOL"], pdf=True)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["netlist"]["actual_connected_pins"], 21)
        self.assertEqual(out["layout"]["over_title"], 0)
        if importlib.util.find_spec("pymupdf") is not None:
            import pymupdf

            with pymupdf.open(output / "schematic.pdf") as doc:
                p = doc[0]
                for value in (*CONTEST, "项目名称 555定时器功能样例"):
                    rect, = p.search_for(value)
                    self.assertGreater(rect.x0, p.rect.width / 2)
                    self.assertGreater(rect.y0, p.rect.height * 0.75)
                self.assertIn("输出与负载", p.get_text())
