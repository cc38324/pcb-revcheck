"""Workbench tests, including an optional native executable integration."""

from copy import deepcopy
import json
from math import exp
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from pcb_revcheck.board import Component, PhysicalPad
from pcb_revcheck.eda import Record
from pcb_revcheck.geometry import Shape
from pcb_revcheck.workbench.analysis import interpret_pi, interpret_si
from pcb_revcheck.workbench.circuit import solve
from pcb_revcheck.workbench.common import read_data, write_data
from pcb_revcheck.workbench.modules import _entry, _require_connected, compose
from pcb_revcheck.workbench.supply import check_supply, parse_page
from types import SimpleNamespace


def html(code="C1234", stock=5, *, embedded_code=None, model="RK806-1"):
    product={"@type":"Product","sku":code,"mpn":model,"brand":{"name":"Rockchip"},
             "additionalProperty":[{"name":"Package","value":"QFN-68(7x7)"}]}
    inner={"productCode":embedded_code or code,"productModel":model,"stockNumber":stock}
    next_data={"props":{"pageProps":{"webData":inner}}}
    return '<script type="application/ld+json">'+json.dumps(product)+'</script>'+\
           '<script type="application/json" id="__NEXT_DATA__">'+json.dumps(next_data)+'</script>'


def rc_spec():
    return {"schema":1,"evidence":"Ideal RC analytical fixture",
            "parts":[{"ref":"V1","kind":"V","plus":"VIN","minus":"0","value":3.3},
                     {"ref":"R1","kind":"R","plus":"VIN","minus":"OUT","value":1000},
                     {"ref":"C1","kind":"C","plus":"OUT","minus":"0","value":1e-6}],
            "transient":{"step_s":1e-6,"stop_s":.002},
            "observe":["OUT"],
            "checks":[{"time_s":.001,"node":"OUT","min_v":2.07,"max_v":2.1}]}


class TestCircuit(unittest.TestCase):
    def test_rc_matches_analytic(self):
        _,_,report=solve(rc_spec())
        self.assertTrue(report["ok"])
        self.assertAlmostEqual(report["checks"][0]["actual_v"],3.3*(1-exp(-1)),delta=.001)

    def test_current_and_inductor_are_signed(self):
        spec=rc_spec()
        spec["parts"]=[{"ref":"I1","kind":"I","plus":"0","minus":"V","value":.1},
                       {"ref":"R1","kind":"R","plus":"V","minus":"OUT","value":1},
                       {"ref":"L1","kind":"L","plus":"OUT","minus":"0","value":1e-3}]
        del spec["checks"]
        samples,_,_=solve(spec)
        self.assertAlmostEqual(samples[-1][1],0,places=8)
        spec["parts"]=[{"ref":"V1","kind":"V","plus":"V","minus":"0","value":1.0},
                       {"ref":"R1","kind":"R","plus":"V","minus":"OUT","value":1},
                       {"ref":"L1","kind":"L","plus":"OUT","minus":"0","value":1e-3}]
        samples,_,_=solve(spec)
        self.assertAlmostEqual(samples[999][1],exp(-1),places=3)

    def test_ambiguous_or_false(self):
        s=rc_spec()
        s["checks"][0]["max_v"]=2.078
        self.assertFalse(solve(s)[2]["ok"])
        s["parts"].append({"ref":"R9","kind":"R","plus":"FLOAT","minus":"OTHER","value":1})
        with self.assertRaisesRegex(ValueError,"矩阵奇异"):
            solve(s)


class TestSupply(unittest.TestCase):
    def test_exact_page_or_unknown(self):
        self.assertEqual(parse_page(html(),"C1234")["stock_qty"],5)
        self.assertEqual(parse_page(html(stock=0),"C1234")["stock_qty"],0)
        self.assertIsNone(parse_page(html(embedded_code="C4321"),"C1234")["stock_qty"])
        self.assertIsNone(parse_page(html(),"C835")["identity"])

    def test_aggregates_demand_and_does_not_promote_alt(self):
        with TemporaryDirectory() as folder:
            root=Path(folder)
            a={"mpn":"RK806-1","manufacturer":"Rockchip","package":"QFN-68(7x7)"}
            for code,qty in (("C1234",5),("C1235",200)):
                (root/f"{code}.html").write_text(html(code,stock=qty),encoding="utf-8")
            rows=[{"ref":r,"code":"C1234","required":3,"identity":a,"alternatives":["C1235"]} for r in ("U1","U2")]
            f=root/"lines.json"
            write_data(f,{"schema":1,"lines":rows})
            report=check_supply(f,snapshots=root)
            self.assertFalse(report["ok"])
            self.assertTrue(report["snapshots_only"])
            self.assertTrue(all(x["status"]=="short" and x["total_for_code"]==6 for x in report["lines"]))
            self.assertTrue(report["lines"][0]["alternatives"][0]["requires_review"])


class TestReports(unittest.TestCase):
    def test_missing_si_results_do_not_pass(self):
        row={"net":"DP","pair":["DP","DM"],"min_ohm":81,"max_ohm":99,"driver":"J1.1"}
        raw={"nets":[{"net":"D","nets":["DP","DM"],"pair":["DP","DM"],"segs":[{}],"rx":[{}],
                      "zdiff":[88,90],"drive":{"driver":"J1.1"},"driver_by":"specified",
                      "waves":{"v":[[0,1],[0,.5]]},"status":"ok"}],"assumed_stackup":None,"planes":[15]}
        self.assertFalse(interpret_si({"nets":[]},row,0)["ok"])
        self.assertTrue(interpret_si(raw,row,0)["ok"])
        raw["nets"][0]["waves"]={}
        self.assertFalse(interpret_si(raw,row,0)["ok"])
        self.assertFalse(interpret_si(raw,row,1)["ok"])

    def test_pi_validates_endpoints_current_and_drop(self):
        spec={"net":"VCC","drop_max_v":.005}
        row={"net":"VCC","solved":True,"drop":.001,"status":"ok","segments":1,"current":.1,
             "from":["J1.1"],"to":["J2.1"]}
        self.assertTrue(interpret_pi({"nets":[row]},spec,(["J1.1"],["J2.1"]),0)["ok"])
        self.assertFalse(interpret_pi({"nets":[row]},spec,(["J2.1"],["J1.1"]),0)["ok"])
        self.assertFalse(interpret_pi({"nets":[{**row,"drop":.006}]},spec,(["J1.1"],["J2.1"]),0)["ok"])


class TestModule(unittest.TestCase):
    def test_reject_blind_via(self):
        row=Record("VIA","v",3,2,"",{"viaType":"BLIND_BURIED"})
        with self.assertRaisesRegex(ValueError,"盲埋"):
            _entry(row)

    def test_native_copper_connectivity(self):
        def j(ref,x):
            shp=Shape(((x,1.0),),.3)
            p=PhysicalPad(ref+".1",1,"1","USB",shp.points[0],shp,None,None)
            return Component(ref,1,p.center,0.0,(p,),())
        board=SimpleNamespace(components=[j("J1",0.),j("J2",10.)])
        line={"kind":"LINE","net":"USB","layer":1,"points":[(0,1),(10,1)],"size":[.2]}
        _require_connected(board,["J1","J2"],[line],{"USB"})
        short={**line,"points":[(0,1),(6,1)]}
        with self.assertRaisesRegex(ValueError,"开路或浮铜"):
            _require_connected(board,["J1","J2"],[short],{"USB"})
        with self.assertRaisesRegex(ValueError,"开路或浮铜"):
            _require_connected(board,["J1","J2"],[{**line,"layer":2}],{"USB"})

    def test_maps_only_declared_ports_and_namespaces_internal_nets(self):
        with TemporaryDirectory() as t:
            d=Path(t)
            write_data(d/"base.json",{"parts":[{"ref":"R1","nets":{"1":"GND"}}]})
            write_data(d/"module.json",{"schema":1,"ports":{"VDD":"supply","GND":"return"},
                          "refs":["C1","R2"],"parts":[{"ref":"C1","nets":{"1":"MID","2":"GND"}},
                                                    {"ref":"R2","nets":{"1":"VDD","2":"MID"}}],
                          "source_identity":{},"provenance":"fixture","symbols":[],"footprints":[]})
            def item(instance,first,second):
                return {"instance":instance,"module":"module.json","ref_map":{"C1":first,"R2":second},
                        "ports":{"VDD":"3V3","GND":"GND"},"region_mm":[1,1,3,3]}
            plan={"schema":1,"brief":"reuse", "base_design":"base.json",
                  "modules":[item("A","C1","R2"),item("B","C2","R3")]}
            p=d/"plan.json"
            write_data(p,plan)
            compiled,contract=compose(p)
            out={r["ref"]:r for r in compiled["parts"]}
            self.assertEqual(out["C1"]["nets"]["1"],"A__MID")
            self.assertEqual(out["C2"]["nets"]["1"],"B__MID")
            self.assertEqual(out["R3"]["nets"]["1"],"3V3")
            self.assertEqual(contract["modules"]["B"]["mode"],"schematic")
            incomplete=deepcopy(plan)
            incomplete["modules"][1]["ports"].pop("GND")
            write_data(p,incomplete)
            with self.assertRaisesRegex(ValueError,"端口"):
                compose(p)


class TestNative(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("PCB_REVCHECK_TEST_EASYEDATOOL"),"未配置原生测试工具")
    def test_reproducible_demo(self):
        from pcb_revcheck.workbench.demo import run_demo
        script=Path(__file__).resolve().parents[1]/"skills"/"easyeda-hardware-design"/"scripts"
        import sys
        sys.path.insert(0,str(script))
        try:
            from titleblock import stamp_generated
        finally:
            sys.path.remove(str(script))
        with TemporaryDirectory() as t:
            out=Path(t)/"demo"
            result=run_demo(out,os.environ["PCB_REVCHECK_TEST_EASYEDATOOL"],stamp_generated)
            self.assertEqual(result["transferred_copper_records"],3)
            self.assertTrue(result["native_constraint_readback"])
            self.assertFalse((out/"rejected-stack-project").exists())
            self.assertTrue((out/"project"/"workbench-checks"/"schematic.pdf").is_file())
            report=read_data(out/"project"/"workbench-report.json")
            source=report["contract"]["modules"]["USB_TEST"]["source_board"]
            self.assertTrue((out/"project"/source).resolve().is_file())
            analysis=read_data(out/"sipi-results"/"analysis.json")
            self.assertTrue((out/"sipi-results"/analysis["source_board"]).resolve().is_file())
            self.assertTrue(read_data(out/"batch-dfm-result.json")["ok"])
