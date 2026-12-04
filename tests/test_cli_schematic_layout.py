import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from xml.etree import ElementTree


SKILL = Path(__file__).resolve().parents[1] / "skills" / "easyeda-cli-schematic"
sys.path.insert(0, str(SKILL / "scripts"))
from circuit_input import extract, native_inventory
from layout import audit_routes, functional_groups, plan
from native import PageSource, compact, saved_drawing, saved_inventory, wires_input, write_seed
from preview_svg import render
from read_eda import pages


SYMBOL = "36debe450f364a14"
DEVICE = "54a6f9333b6546c6"
UNIT = "TEST.1"


def make_catalog():
    def doc(typ, uuid, *rows):
        return {"type": typ, "rows": [["DOCHEAD", "", {"docType": typ, "uuid": uuid}], *rows]}

    return {"schema": 1, "documents": {
        DEVICE: doc("DEVICE", DEVICE, ["META", "META", {"title": "Test device", "attributes": {"Value": "1k"}}]),
        SYMBOL: doc("SYMBOL", SYMBOL,
                    ["META", "META", {"title": "Schematic layout test"}],
                    ["PART", UNIT, {"BBOX": [-10, -4, 10, 4]}],
                    ["RECT", "body", {"partId": UNIT, "dotX1": -10, "dotY1": 4, "dotX2": 10, "dotY2": -4,
                                      "yAxisDirection": "up"}],
                    *[["PIN", "pin" + str(n), {"x": x, "y": 0, "length": 10,
                                                "rotation": angle, "partId": UNIT, "yAxisDirection": "up"}]
                      for n, x, angle in ((1, -20, 0), (2, 20, 180))],
                    *[["ATTR", "pinNo" + str(n), {"parentId": "pin" + str(n), "key": "Pin Number", "value": str(n)}]
                      for n in (1, 2)])}}


def part(ref, nets=None, nc=()):
    return {"ref": ref, "mpn": "TEST", "value": "1k", "nets": nets or {}, "nc": list(nc),
            "units": [{"device": DEVICE, "symbol": SYMBOL, "footprint": None, "unit": UNIT}]}


def circuit(*parts):
    return {"schema": 1, "project": "Schematic-Test", "parts": list(parts)}


class IndependentSchematicTests(unittest.TestCase):
    def setUp(self):
        self.catalog = make_catalog()
        self.data = circuit(part("R1", {"2": "Signal_a"}, ("1",)), part("R2", {"1": "Signal_a"}))
        self.rules = {"paper": "A4", "groups": [{"id": "signal", "title": "Test stage", "anchors": ["R1"]}]}

    def test_deterministic_orthogonal_block_route(self):
        p = plan(self.data, self.catalog, self.rules)
        self.data["parts"].reverse()
        self.assertEqual(p, plan(self.data, self.catalog, self.rules))
        self.assertEqual(len(p["pages"]), 1)
        self.assertEqual(p["connected_pins"], 2)
        wire, = p["pages"][0]["wires"]
        self.assertEqual(wire["net"], "Signal_a")
        self.assertEqual(wire["pin_ids"], [["R1", "2"], ["R2", "1"]])
        self.assertIsNone(wire["label"])
        self.assertEqual(len(wire["points"]), 2)
        self.assertEqual(p["local_wires"], 1)

    def test_more_parts_spill_onto_pages_without_overlap(self):
        self.data["parts"].extend(part(f"C{i}", {"1": "GND", "2": "VDDA"}) for i in range(120))
        p = plan(self.data, self.catalog, self.rules)
        self.assertGreater(len(p["pages"]), 1)
        self.assertEqual(p["parts"], 122)
        actual = {u["ref"] for page in p["pages"] for b in page["blocks"] for u in b["units"]}
        self.assertEqual(actual, {x["ref"] for x in self.data["parts"]})
        self.assertEqual(p["connected_pins"], 242)

    def test_unambiguous_domain_nets_without_guessing_shared_rails(self):
        signal = part("R1", {"1": "GND", "2": "BUS_CMD"})
        coupled = part("R2", {"1": "GND", "2": "BUS_CMD"})
        analog = part("C1", {"1": "VDD_A", "2": "GND"})
        shared = part("C2", {"1": "GND", "2": "VDD"})
        rules = [{"id": "bus", "title": "Bus", "anchors": ["R1"]},
                 {"id": "analog", "title": "Analog supply", "net_patterns": ["VDD_A*"]}]
        _, owner = functional_groups([signal, coupled, analog, shared], rules)
        self.assertEqual(owner, {"R1": "bus", "R2": "bus", "C1": "analog", "C2": "unassigned"})

    def test_rejects_source_coordinates_and_contradictory_pin_data(self):
        for field in ("x", "sheet", "wires"):
            with self.subTest(field=field):
                x = copy.deepcopy(self.data)
                x["parts"][0]["units"][0][field] = 17
                with self.assertRaisesRegex(ValueError, "unknown fields"):
                    plan(x, self.catalog, self.rules)
        x = copy.deepcopy(self.data)
        x["parts"][0]["nc"] = ["2"]
        with self.assertRaisesRegex(ValueError, "connected NC"):
            plan(x, self.catalog, self.rules)
        x["parts"][0]["nc"] = ["3"]
        with self.assertRaisesRegex(ValueError, r"R1\.3"):
            plan(x, self.catalog, self.rules)

    def test_intersecting_different_nets_are_rejected(self):
        page = {"name": "Bad", "blocks": [], "wires": [
            {"net": "A", "points": [(2, 4), (6, 4)], "pin_ids": []},
            {"net": "B", "points": [(4, 2), (4, 6)], "pin_ids": []},
        ]}
        with self.assertRaisesRegex(ValueError, "paths collide"):
            audit_routes(page)

    def test_assembler_builds_chip_circuit_before_paginating(self):
        chip = '27bfa9192b05431a'
        syms = self.catalog['documents']
        syms[chip] = {'type':'SYMBOL','rows':[
            ['DOCHEAD','',{'docType':'SYMBOL','uuid':chip}],
            ['PART','TEST.1',{'BBOX':[-40,-22,40,22]}],
            *[['PIN',f'p{i}',{'x':x,'y':y,'rotation':rot,'partId':UNIT,'yAxisDirection':'up'}]
              for i,x,y,rot in [(1,-40,0,0),(2,40,0,180),(3,-40,-10,0),(4,40,-10,180)]],
            *[['ATTR',f'a{i}',{'parentId':f'p{i}','key':'Pin Number','value':str(i)}] for i in range(1,5)]]}
        u=part('U1',{'1':'SW','2':'VDD_CORE','3':'GND','4':'INPUT'})
        u['units'][0]['symbol']=chip
        supplies=[part('C1',{'1':'GND','2':'VDD_CORE'}),part('C2',{'1':'VDD_CORE','2':'GND'})]
        inp=circuit(u,part('L1',{'1':'SW','2':'VDD_CORE'}),*supplies)
        rules={'groups':[{'id':'power','title':'Buck','anchors':['U1'],'members':['C1','C2']}]}
        p=plan(inp,self.catalog,rules)
        self.assertEqual(p,plan({**inp,'parts':list(reversed(inp['parts']))},self.catalog,rules))
        page,=p['pages']
        units={u['ref']:u for u in page['blocks'][0]['units']}
        self.assertEqual(units['L1']['rotation'],180)
        self.assertLess(units['L1']['at'][0],units['U1']['at'][0])
        self.assertNotEqual(units['C1']['rotation'],units['C2']['rotation'])
        rail=next(w for w in page['wires'] if len(w['pin_ids'])==3)
        self.assertEqual(rail['net'],'VDD_CORE')
        self.assertEqual(set(map(tuple,rail['pin_ids'])),{('U1','2'),('C1','2'),('C2','1')})
        self.assertIn('branches',rail)
        ground=next(w for w in page['wires'] if w.get('flag',{}).get('kind')=='Ground')
        self.assertEqual(set(map(tuple,ground['pin_ids'])),{('C1','1'),('C2','2')})
        self.assertGreater(p['local_wires'],2)
        generated=wires_input(page)
        self.assertTrue(any(isinstance(w['line'][0],list) for w in generated))

    def test_collision_audit_rejects_disconnected_branch(self):
        pg={'name':'Fail','blocks':[],'wires':[{'net':'SIGNAL','points':[(0,0),(8,0)],
            'branches':[[(4,0),(4,10)]],'pin_ids':[]}]}
        with self.assertRaisesRegex(ValueError,'missing junction'):
            audit_routes(pg)
        pg['wires'][0]['points'].insert(1,(4,0))
        audit_routes(pg)

    def test_saved_native_geometry_checks_same_name_does_not_hide_break(self):
        pg={'name':'P01','height':100,'blocks':[{'units':[{'ref':'A','pins':[{'pin':'1','at':[3,10]}]},
                                                      {'ref':'B','pins':[{'pin':'1','at':[30,10]}]}]}],
            'wires':[{'net':'WIRE','pin_ids':[['A','1'],['B','1']],'points':[[3,10],[30,10]]}]}
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/'P01.esch2'
            def make_split(b):
                s=PageSource('page','P01','schematic',1)
                s.attr('a','NET','WIRE')
                if b!='a': s.attr(b,'NET','WIRE')
                for i,wire,x,y in [('seg1','a',3,15),('seg2',b,15,30)]:
                    s.put('LINE',i,{'lineGroup':wire,'startX':x,'endX':y,'startY':90,'endY':90,'yAxisDirection':'up'})
                f.write_text(''.join(s.text),encoding='utf-8')
                return saved_drawing(pg,f)
            split=make_split('b')
            self.assertTrue(split['wire_shapes_match'])
            self.assertFalse(split['local_circuits_match'])
            self.assertTrue(make_split('a')['local_circuits_match'])

    def test_native_source_extraction_discards_original_placement(self):
        p = plan(self.data, self.catalog, self.rules)
        net = {"components": {"1": {"props": {"Designator": "R1"}, "pinInfoMap": {"2": {"net": "Signal_a"}}},
                              "2": {"props": {"Designator": "R2"}, "pinInfoMap": {"1": {"net": "Signal_a"}}}}}
        self.assertEqual(native_inventory(net)["pins"], [["R1", "2", "Signal_a"], ["R2", "1", "Signal_a"]])
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            index = write_seed(root / p["project"], p, self.catalog)
            net_path = root / "exported.net"
            net_path.write_text(json.dumps(net), encoding="utf-8")
            docs = pages(index)
            actual, nc = saved_inventory(docs)
            self.assertEqual(sum(actual.values()), 2)
            self.assertEqual(nc, {("R1", "1"): 1})
            original, library = extract(index, net_path, p["project"])
            file = docs[0][2]
            changed = []
            for line in file.read_text(encoding="utf-8").splitlines():
                h, b = line.split("||", 1)
                if json.loads(h)["type"] == "COMPONENT":
                    body = json.loads(b.removesuffix("|"))
                    body.update(x=-1943, y=5321, rotation=270, isMirror=True)
                    line = h + "||" + compact(body) + "|"
                changed.append(line)
            file.write_text("\n".join(changed) + "\n", encoding="utf-8")
            self.assertEqual(extract(index, net_path, p["project"]), (original, library))
            self.assertEqual(plan(original, library, self.rules)["connected_pins"], 2)
            image = root / "from-disk.svg"
            self.assertEqual(render(file, "P01", p["project"], image, 1, 1)["omitted"], {})
            self.assertIn("translate(-1943 -5321)", image.read_text(encoding="utf-8"))
            ElementTree.parse(image)


if __name__ == "__main__":
    unittest.main()
