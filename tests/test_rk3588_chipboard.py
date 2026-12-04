import copy
from collections import Counter
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "examples" / "rockchip-factory" / "scripts"))
import chipboard
from geometry import intersects, segments
from native import contest_lines, saved_drawing, saved_inventory
from read_eda import attributes, documents, page_rows, pages
from repair_power_sheet import glyph_refresh


class RK3588ChipBoardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = chipboard.read()
        cls.data, cls.catalog, cls.rules, cls.summary = chipboard.circuit(cls.rows)
        cls.plan = chipboard.layout_board(cls.data, cls.catalog, cls.rules)

    def test_real_chips_and_subsystems(self):
        self.assertEqual(self.summary["soc_pins"], 1088)
        self.assertEqual(self.summary["ddr_channels"], 4)
        self.assertEqual(self.summary["parts"], 1029)
        parts = chipboard.part_map(self.rows)
        self.assertFalse(any("CM3588" in p["value"] for p in self.rows))
        self.assertEqual(parts["U6300"]["48"]["state"], "NC")
        self.assertEqual(parts["U1000"]["AM34"]["state"], "open")
        for fit in ("R3811", "R2503", "R2512", "R5018", "R5039"):
            self.assertEqual(parts[fit]["1"]["fit"], "DNP")

    def test_mutations_are_not_masked_by_existing_parts(self):
        for ref, pin, patch, why in [
            ("U3800", "B2", {"net": "INCORRECT_DQ"}, "DDR 通道 A"),
            ("R4003", "1", {"net": "INCORRECT_DS"}, "eMMC strobe"),
            ("R2503", "1", {"fit": ""}, "不可绕过 VBUS"),
            ("J2502", "9", {"net": "INCORRECT_TX"}, "SuperSpeed"),
            ("J2600", "B11", {"net": "LANE_SWAP"}, "Type-C SuperSpeed"),
            ("U6300", "45", {"net": "PCIe_SWAP"}, "Wi-Fi PCIe"),
            ("U1000", "AC30", {"net": "MISSING_BT"}, "蓝牙 UART"),
            ("LCD5200", "19", {"net": "WRONG_DSI"}, "MIPI DSI"),
        ]:
            with self.subTest(ref=ref, pin=pin):
                changed = copy.deepcopy(self.rows)
                next(r for r in changed if (r["ref"], r["pin"]) == (ref, pin)).update(patch)
                with self.assertRaisesRegex(ValueError, why):
                    chipboard.coverage(changed)

    def test_all_ddr_pages_have_facing_chips_and_actual_signal_wires(self):
        for k, group in enumerate(("ddr-a", "ddr-b", "ddr-c", "ddr-d")):
            with self.subTest(group=group):
                page, = [p for p in self.plan["pages"] if any(b["group"]==group for b in p["blocks"])]
                block, = page["blocks"]
                ram = "U3800" if k < 2 else "U3801"
                self.assertTrue(any(c["type"] == "aligned-bus" for c in block["circuits"]))
                traces = [w for w in page["wires"] if {p[0] for p in w["pin_ids"]} == {"U1000", ram}]
                self.assertGreaterEqual(len(traces), 32)
                for w in traces:
                    self.assertIsNone(w["label"])
                    self.assertEqual(len(w["points"]), 2)
                    self.assertEqual(w["points"][0][1], w["points"][1][1])

    def test_power_detail_has_no_orphan_passive_and_keeps_kelvin_branches_separate(self):
        page=self.plan["pages"][4]
        self.assertEqual({b["group"] for b in page["blocks"]},
                         {"pmic-input","control","discrete-input","discrete-sense","rails","pmic-sense"})
        for b in page["blocks"]:
            grouped=[i for c in b["circuits"] for i in c["instances"]]
            self.assertEqual(sorted(grouped),sorted(u["id"] for u in b["units"]))
            self.assertEqual(len(set(grouped)),len(grouped))
        for r,c in [("R2201","C2206"),("R2300","C2304"),("R2306","C2323")]:
            a=next(w for w in page["wires"] if { (r,"1"),(c,"1")} <= set(map(tuple,w["pin_ids"])))
            b=next(w for w in page["wires"] if { (r,"2"),(c,"2")} <= set(map(tuple,w["pin_ids"])))
            self.assertEqual(a["net"],b["net"])
            self.assertFalse(any(intersects(x,y,u,v) for x,y in segments(a) for u,v in segments(b)))

    def test_saved_capacitors_use_native_polylines(self):
        idx=chipboard.HARDWARE / f"{chipboard.PROJECT}.eprj3"
        checked=0
        for _,_,path in pages(idx):
            ds=documents(path)
            a=attributes(page_rows(ds))
            for kind,cid,u in page_rows(ds):
                if kind!="COMPONENT":
                    continue
                ref=a[cid].get("Designator",{}).get("value","")
                if not ref.startswith("C") or not ref[1:].isdigit():
                    continue
                cap=ds[a[cid]["Symbol"]["value"]][1]
                strokes=[(k,d) for k,_,d in cap if k in {"LINE","POLY"}]
                self.assertEqual([k for k,_ in strokes],["POLY"]*4,ref)
                vertical=[d["points"] for _,d in strokes if d["points"][0]["x"]==d["points"][1]["x"]]
                self.assertEqual(len(vertical),2,ref)
                self.assertNotEqual(vertical[0][0]["x"],vertical[1][0]["x"],ref)
                checked+=1
        self.assertGreater(checked,300)
        raw=pages(idx)[4][2].read_bytes()
        self.assertEqual(glyph_refresh(raw,self.catalog["documents"]),(raw,0))

    def test_saved_project_preserves_real_routes_nc_and_title(self):
        path = chipboard.HARDWARE / f"{chipboard.PROJECT}.eprj3"
        items = pages(path)
        self.assertEqual(len(items), 34)
        title = set(contest_lines(chipboard.TITLE))
        for p, (name, _, f) in zip(self.plan["pages"], items, strict=True):
            with self.subTest(page=name):
                self.assertEqual(p["name"], name)
                check = saved_drawing(p, f)
                for key in ("wire_shapes_match", "local_circuits_match", "symbol_clearance_match", "flags_match"):
                    self.assertTrue(check[key], (key, name))
                texts = Counter(r["value"] for k, _, r in page_rows(documents(f)) if k=="TEXT" and "value" in r)
                self.assertTrue(title <= texts.keys())
                if name=="P05":
                    headings=[b["title"] for b in p["blocks"]]
                    captions=[a["text"] for b in p["blocks"] for a in b.get("captions",())]
                    self.assertEqual(texts,Counter([*title,f"{name} / 34    A3",*headings,*captions]))
        actual, nc = saved_inventory(items)
        self.assertEqual({ref for _, ref, *_ in actual}, {p["ref"] for p in self.rows})
        self.assertEqual(set(nc), {(p["ref"], p["pin"]) for p in self.rows if p["state"]=="NC"})
