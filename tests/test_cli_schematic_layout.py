import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from xml.etree import ElementTree


SKILL = Path(__file__).resolve().parents[1] / "skills" / "easyeda-cli-schematic"
sys.path.insert(0, str(SKILL / "scripts"))
from circuit_input import extract, native_inventory, read_json
from layout import audit_routes, functional_groups, plan
from native import PageSource, compact, saved_drawing, saved_inventory, stable_id, unfinished_pages, wires_input, write_seed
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


def interface_fixture(catalog):
    """Two devices with data pins on the left, as in the MP157 J2/U11 failure."""
    rows=catalog['documents'][SYMBOL]['rows']
    rows[:]=[r for r in rows if r[0] not in ('RECT','PIN','ATTR')]
    rows.extend([['RECT','body',{'partId':UNIT,'dotX1':-10,'dotX2':30,'dotY1':20,'dotY2':-30,
                                  'yAxisDirection':'up'}]])
    for n,py in [(1,10),(2,0),(3,-10)]:
        rows.extend([['PIN',f'p{n}',{'partId':UNIT,'x':-20,'y':py,'length':10,'rotation':0,'yAxisDirection':'up'}],
                     ['ATTR',f'pn{n}',{'key':'Pin Number','parentId':f'p{n}','value':str(n)}],
                     ['ATTR',f'txt{n}',{'key':'Pin Name','parentId':f'p{n}','value':f'PIN{n}',
                                       'x':-6,'y':py,'valueVisible':True,'align':'LEFT_MIDDLE','yAxisDirection':'up'}]])
    return circuit(part('J2',{'1':'HOST_DM','2':'HOST_DP','3':'GND'}),
                   part('U11',{'1':'HOST_DM','2':'HOST_DP','3':'GND'}))


class IndependentSchematicTests(unittest.TestCase):
    def setUp(self):
        self.catalog = make_catalog()
        self.data = circuit(part("R1", {"2": "Signal_a"}, ("1",)), part("R2", {"1": "Signal_a"}))
        self.rules = {"paper": "A4", "groups": [{"id": "signal", "title": "Test stage", "anchors": ["R1"]}]}

    def test_explicit_rows_repack_groups_without_altering_other_plans(self):
        rules = {"paper":"A4", "groups":[
            {"id":"a","title":"A","anchors":["R1"]},
            {"id":"b","title":"B","anchors":["R2"]}]}
        baseline = plan(self.data, self.catalog, rules)
        cfg = {"rows":[["b","a"]],"widths":{"b":400}}
        result = plan(self.data,self.catalog,dict(rules,page_rows=[cfg]))
        a,b = result["pages"][0]["blocks"]
        self.assertLess(b["frame"][2],a["frame"][0])
        self.assertEqual(b["frame"][1],a["frame"][1])
        self.assertEqual(plan(self.data,self.catalog,rules),baseline)
        audit_routes(result["pages"][0])
        for bad in [[{"rows":[["a"]]}],[{"rows":[["a","b","b"]]}],
                    [dict(cfg,widths={"b":2})],[cfg,cfg],[dict(cfg,top=810)]]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                plan(self.data,self.catalog,dict(rules,page_rows=bad))

    def test_schematic_selection_and_total_editor_page_count(self):
        from contextlib import nullcontext
        from unittest.mock import Mock
        from native import select_schematic, verify_project
        p=plan(self.data,self.catalog,self.rules)
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            index=write_seed(root/p["project"],p,self.catalog)
            saved=pages(index)
            title,uid,path=saved[0]
            obj=json.loads(index.read_text(encoding="utf8"))
            profile=obj["profile"]
            profile["schematics"]["other"]={"name":"Second"}
            profile["sheets"]["new"]={"uuid":"new","title":"P02","schematic_uuid":"other"}
            index.write_text(json.dumps(obj),encoding="utf8")
            with self.assertRaises(ValueError):
                pages(index)
            self.assertEqual(pages(index,"Schematic1"),saved)
            self.assertEqual(pages(index,"other")[0][0],"P02")
            other={"name":"P02","blocks":[{"units":[{"ref":"R3"}]}]}
            combined=dict(p,pages=p["pages"]+[other])
            data=dict(self.data,parts=self.data["parts"]+[part("R3",{"1":"Signal_a"})])
            reduced,local=select_schematic(combined,data,saved)
            self.assertEqual(reduced["connected_pins"],2)
            self.assertEqual(local["parts"],self.data["parts"])
            client=Mock(where=root)
            client.session.return_value=nullcontext()
            client.open_page.return_value={"version":"4.1.128"}
            client.on.return_value={"parts":["R1","R2"],"pins":[["R1","2","Signal_a"],["R2","1","Signal_a"]]}
            report={}
            verify_project(combined,data,index,client,report,schematic="Schematic1")
            client.open_page.assert_called_once_with(uid,2)
            self.assertTrue(report["exact_pin_net_match"])
            self.assertEqual(report["parts"],2)
            self.assertEqual(report["project_page_count"],2)
            self.assertEqual(len(report["pages"]),1)
            for invalid in [dict(other,name="P01"),dict(other,blocks=[{"units":[{"ref":"R1"}]}])]:
                with self.assertRaises(ValueError):
                    select_schematic(dict(p,pages=p["pages"]+[invalid]),data,saved)

    def test_wire_font_units_and_saved_size(self):
        from native import attribute_size, drawing_ok
        self.assertEqual(attribute_size(7,"4.1.69"),.07)
        self.assertEqual(attribute_size(7,"4.1.128"),7)
        p=plan(self.data,self.catalog,self.rules)
        with tempfile.TemporaryDirectory() as d:
            index=write_seed(Path(d)/p["project"],p,self.catalog)
            _,_,file=pages(index)[0]
            pg=copy.deepcopy(p["pages"][0])
            pg["wires"][0].update(label=[10,10],size=7)
            rows=file.read_text(encoding="utf8").splitlines()
            rows.insert(2,compact({"type":"ATTR","id":"small","ticket":999})+"||"+
                        compact({"key":"NET","parentId":"w","value":pg["wires"][0]["net"],
                                 "fontSize":.07,"valueVisible":True})+"|")
            file.write_text("\n".join(rows)+"\n",encoding="utf8")
            actual=saved_drawing(pg,file)
            self.assertFalse(actual["label_size_match"])
            self.assertFalse(drawing_ok(actual))

    def test_custom_supply_is_only_grouped_when_requested(self):
        inp=circuit(part("C1",{"1":"LOGIC_A","2":"GND"}),
                    part("C2",{"1":"GND","2":"LOGIC_A"}))
        stage={"id":"panel","title":"Bypass","anchors":["C1"],"members":["C2"]}
        def draw(**kw):
            return plan(inp,self.catalog,{"groups":[dict(stage,**kw)]})["pages"][0]
        self.assertFalse(any(w.get("flag") for w in draw()["wires"] if w["net"]=="LOGIC_A"))
        page=draw(supply_nets=["LOGIC_A"])
        audit_routes(page)
        rail,=[w for w in page["wires"] if w["net"]=="LOGIC_A"]
        self.assertEqual(rail["flag"]["kind"], "Power")
        self.assertEqual(set(map(tuple,rail["pin_ids"])),{("C1","1"),("C2","2")})
        for bad in (["GND"],["UNKNOWN"],"LOGIC_A"):
            with self.assertRaises(ValueError):
                draw(supply_nets=bad)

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

    def test_port_pair_faces_its_real_pins_without_retracing(self):
        data=interface_fixture(self.catalog)
        rules={'groups':[{'id':'host','title':'Host','anchors':['J2','U11']}]}
        p=plan(data,self.catalog,rules)
        page,=p['pages']
        block,=page['blocks']
        self.assertEqual(block['circuits'][0]['type'],'interface')
        j,u=block['units']
        self.assertEqual((j['ref'],u['ref']),('J2','U11'))
        self.assertTrue(j['mirror'])
        self.assertFalse(u['mirror'])
        self.assertEqual(j['glyph'],[j['at'][0]-30,j['at'][1]-20,j['at'][0]+10,j['at'][1]+30])
        for w in page['wires']:
            if w['net'].startswith('HOST_'):
                self.assertEqual(len(w['pin_ids']),2)
                self.assertIsNone(w['label'])
                self.assertGreater(w['points'][1][0],w['points'][0][0])
                self.assertLess(w['points'][-2][0],w['points'][-1][0])
        with tempfile.TemporaryDirectory() as dest:
            root=Path(dest)
            index=write_seed(root/p['project'],p,self.catalog)
            f=pages(index)[0][2]
            dest_svg=root/'port.svg'
            render(f,'P01',p['project'],dest_svg,1,1)
            svg=ElementTree.parse(dest_svg).getroot()
            ns={'s':'http://www.w3.org/2000/svg'}
            groups=svg.findall('.//s:g[@data-ref="J2"]',ns)
            self.assertIn('scale(-1 1)',groups[0].get('transform'))
            self.assertEqual(groups[0].findall('s:text',ns),[])
            self.assertTrue(any(t.text=='PIN1' and t.get('text-anchor')=='end' for t in svg.findall('.//s:text',ns)))

    def test_repository_stm32_example_replans_from_its_own_files(self):
        root=SKILL.parents[1]/'examples/stm32mp157'
        index=root/'hardware/MP157-Python/MP157-Python.eprj3'
        original,library=extract(index,root/'spec/netlist.json','MP157-Python')
        p=plan(original,library,read_json(root/'spec/mp157-groups.json'))
        self.assertEqual((p['parts'], p['connected_pins']), (289, 1262))
        saved=pages(index)
        self.assertEqual(len(saved),8)
        for pg,(title,_,f) in zip(p['pages'],saved,strict=True):
            with self.subTest(page=title):
                self.assertEqual(pg['name'],title)
                report=saved_drawing(pg,f)
                self.assertTrue(report['native_wires'])
                for key in ('wire_shapes_match','local_circuits_match','symbol_clearance_match','flags_match'):
                    self.assertTrue(report[key],report)

    def test_audit_does_not_exempt_endpoint_device(self):
        data=interface_fixture(self.catalog)
        # One data net is not enough for automatic pairing. A detour can go around, never through J2.
        data['parts'][1]['nets'].pop('2')
        p=plan(data,self.catalog,{'groups':[{'id':'host','title':'Host','anchors':['J2','U11']}]})
        pg,=p['pages']; j=next(u for b in pg['blocks'] for u in b['units'] if u['ref']=='J2')
        self.assertFalse(j['mirror'])
        route,=[w for w in pg['wires'] if w['net']=='HOST_DM']
        self.assertLess(min(y for _,y in route['points']),j['glyph'][1])
        tip=next(pin['at'] for pin in j['pins'] if pin['pin']=='1')
        x,y=tip; blocked=[tip,(x-12,y),(x-12,y+3),(j['glyph'][2]+20,y+3)]
        w={'net':'HOST_DM','pin_ids':[['J2','1']],'points':blocked,'label':None}
        with self.assertRaisesRegex(ValueError,'crosses a symbol or pin \\(J2\\)'):
            audit_routes({**pg,'wires':[w]})
        with self.assertRaisesRegex(ValueError,'retraces'):
            audit_routes({**pg,'wires':[{**w,'points':[tip,(x-12,y),(x+22,y)]}]})
        with tempfile.TemporaryDirectory() as dest:
            index=write_seed(Path(dest)/p['project'],p,self.catalog)
            _,_,f=pages(index)[0]
            s=PageSource('unused','unused','unused',1)
            s.attr('bad','NET','HOST_DM')
            for a,b in zip(blocked,blocked[1:]):
                s.put('LINE',stable_id(a,b),{'lineGroup':'bad','startX':a[0],'endX':b[0],
                       'startY':pg['height']-a[1],'endY':pg['height']-b[1],'yAxisDirection':'up'})
            original=f.read_text(encoding='utf8')
            end=original.find('{"type":"DOCHEAD"}',1)
            f.write_text(original[:end]+''.join(s.lines[2:])+original[end:],encoding='utf8')
            saved=saved_drawing({**pg,'wires':[w]},f)
            self.assertTrue(saved['wire_shapes_match'])
            self.assertFalse(saved['symbol_clearance_match'])
            self.assertEqual(saved['wires_through_symbols'][0]['hits'],'J2')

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
                f.write_text(''.join(s.lines),encoding='utf-8')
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

    def test_unit_caption_is_a_per_drawing_note(self):
        d=self.data
        rows=self.catalog["documents"][SYMBOL]["rows"]
        rows.append(["PART","TEST.2",{"BBOX":[-10,4,10,-4]}])
        d["parts"][0]["units"].append({**d["parts"][0]["units"][0],"unit":"TEST.2"})
        arranged=plan(d,self.catalog,self.rules)
        with tempfile.TemporaryDirectory() as dest:
            idx=write_seed(Path(dest)/arranged["project"],arranged,self.catalog)
            _,_,file=pages(idx)[0]
            self.assertIn('"value":"2"',file.read_text(encoding='utf-8'))
            live,_=saved_inventory(pages(idx))
            self.assertEqual(sum(live.values()),3)

    def test_resume_does_not_append_to_a_partly_drawn_or_edited_sheet(self):
        arranged=plan(self.data,self.catalog,self.rules)
        with tempfile.TemporaryDirectory() as dest:
            native=pages(write_seed(Path(dest)/arranged["project"],arranged,self.catalog))
            self.assertEqual(len(unfinished_pages(arranged,self.data,native,"Test")),1)
            _,_,f=native[0]
            original=f.read_text(encoding="utf-8")
            it=original.index('{"type":"DOCHEAD"}',1)
            s=PageSource("temp","P01","schema",1)
            s.put("WIRE","stray",{"groupId":"","zIndex":255})
            f.write_text(original[:it]+s.lines[-1]+original[it:],encoding="utf-8")
            with self.assertRaisesRegex(ValueError,"partly drawn"):
                unfinished_pages(arranged,self.data,native,"Test")


if __name__ == "__main__":
    unittest.main()
