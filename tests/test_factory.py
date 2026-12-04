import hashlib
import json
from pathlib import Path
import tempfile
import tomllib
import unittest
from copy import deepcopy

from pcb_revcheck.eda import InputError
from pcb_revcheck.factory.evidence import Pin, _cavity, _cell, _qfn_role, profile, sources
from pcb_revcheck.factory.library import raw_records
from pcb_revcheck.factory.rules import _auxiliary_toml, _dfm_toml, _native_toml, _validate
from pcb_revcheck.factory.stencil import verify_windows, windows


EXAMPLES = Path(__file__).resolve().parents[1]/"examples"/"rockchip-factory"


class FactoryTests(unittest.TestCase):
    def test_baseline_cell_assigns_underscore_and_wrap_to_same_label(self):
        spans=[((11,3),"DDR_"),((33,3),"CH"),((11,7),"1"),((11,11),"_from_next_cell")]
        self.assertEqual(_cell(spans,(10,0,50,10)),"DDR_CH1")
        self.assertEqual(_cell(spans,(10,10,50,20)),"_from_next_cell")

    def test_raster_requires_enclosed_cavity_not_any_red_mark(self):
        ring={(x,y) for x in range(2,7) for y in range(2,7) if x in (2,6) or y in (2,6)}
        self.assertEqual(_cavity(ring,9),9)
        self.assertEqual(_cavity(ring-{(2,4)},9),0)
        self.assertEqual(_cavity({(x,y) for x in range(2,7) for y in range(2,7)},9),0)

    def test_sources_require_the_locked_bytes(self):
        with tempfile.TemporaryDirectory() as t:
            d=Path(t)
            path=d/"sample.pdf"
            path.write_bytes(b"%PDF-lock-example")
            entry={"file":path.name,"sha256":hashlib.sha256(path.read_bytes()).hexdigest(),
                   "revision":"test","url":"https://example.invalid/sample.pdf"}
            pins={"datasheet":entry,"crosscheck":entry}
            self.assertIn(path.name,sources(pins,d))
            path.write_bytes(b"%PDF-different")
            with self.assertRaisesRegex(InputError,"SHA-256"):
                sources(pins,d)

    def test_rk806_role_distinguishes_feedback_from_output_and_preserves_ep_role(self):
        def classify(n,name,direction):
            return _qfn_role(Pin(n,name,direction,15,1,(),()))
        self.assertEqual(classify("5","VOUT8","I"),("BUCK8","in"))
        self.assertEqual(classify("52","VCC1","I"),("BUCK1","power"))
        self.assertEqual(classify("50","SW1","O"),("BUCK1","out"))
        self.assertEqual(classify("16","MISO/PWRCRTL3","I/O"),("SPI_I2C","io"))
        self.assertEqual(classify("69","ePAD","G"),("SYS_GND","ground"))
        with self.assertRaises(InputError):
            classify("4","AMBIGUOUS","I")

    def test_stencil_rejects_bad_geometry_and_keeps_nine_separate_paths(self):
        rule=profile(EXAMPLES/"library/profiles/rk806-1.json")["trial_stencil"]
        plan,report=windows(5.5,5.5,rule)
        verify_windows([{"path":a.path()} for a in plan],plan,"unit test")
        self.assertEqual(len(plan),9)
        self.assertAlmostEqual(report["coverage"],.55,places=2)
        self.assertAlmostEqual(report["area_ratio"],3.4,places=6)
        should_fail=[
            {**rule,"via_keepouts_mm":[[0,0,.12]]},
            {**rule,"window_x_mm":2.0},
            {**rule,"foil_mm":1.0},
            {**rule,"coverage_min":.58},
            {**rule,"web_mm":0},
        ]
        for settings in should_fail:
            with self.subTest(settings=settings),self.assertRaises(InputError):
                windows(5.5,5.5,settings)
        with self.assertRaises(InputError):
            verify_windows([{"path":plan[0].path()}]*9,plan,"duplicate")

    def test_applies_active_records_and_preserves_tombstones(self):
        base='{"type":"PAD","ticket":1,"id":"e1"}||{"num":"1"}|'
        other='{"type":"PAD","ticket":2,"id":"e2"}||{"num":"2"}|'
        gone='{"type":"PAD","ticket":3,"id":"e1"}|||'
        self.assertEqual(len(raw_records([base,other,gone])),1)

    def test_rockchip_example_profiles_and_board_have_matching_bindings(self):
        recipes={k:profile(EXAMPLES/f"library/profiles/{k}.json") for k in ("rk3588","rk806-1")}
        self.assertEqual({k:v["catalog"]["lcsc"] for k,v in recipes.items()},
                         {"rk3588":"C5156490","rk806-1":"C5156483"})
        board=tomllib.loads((EXAMPLES/"hardware/board.toml").read_text(encoding="utf-8"))
        nets={(p["ref"],n):v for p in board["parts"] for n,v in p["nets"].items()}
        rules=json.loads((EXAMPLES/"spec/board-rules.json").read_text(encoding="utf-8"))
        self.assertEqual(_validate(rules,nets),1)

    def test_rule_compiler_requires_exact_pad_binding_and_reports_missing_inputs(self):
        plan={"schema":1,"intent":"validation_only","pairs":[{
            "name":"USB","rule":"USB90","source":"Rockchip V1.3 table",
            "positive":{"ref":"U1","pad":"AL12","net":"DP"},
            "negative":{"ref":"U1","pad":"AM12","net":"DM"},
            "target_ohm":90,"relative_tolerance":.1,"skew_lt_mm":.508,
            "length_lt_mm":152.4,"max_vias_per_net":6,"gap_mm":.15,"width_min_mm":.11}],
            "ground_exceptions":[{"ref":"C1","pad":"2","net":"GND","layer":2,"reason":"guide"}],
            "thermal":[{"ref":"U1","absolute_tj_lt_c":125,"theta_jc_c_per_w":.12,"source":"manufacturer"}]}
        nets={("U1","AL12"):"DP",("U1","AM12"):"DM"}
        self.assertEqual(_validate(plan,nets),1)
        with self.assertRaisesRegex(InputError,"无法精确绑定"):
            _validate(plan,{("U1","AL12"):"DM",("U1","AM12"):"DP"})
        text=_native_toml(plan)
        self.assertIn("skew = 0.508",text)
        self.assertIn('positive = "DP"',text)
        self.assertIn("[[dfm.ground_exceptions]]",_dfm_toml(plan))
        self.assertNotIn("[thermal.parts",_auxiliary_toml(plan))
        bad=deepcopy(plan)
        bad["thermal"][0]["case"]={"ta":25,"p":3}
        with self.assertRaisesRegex(InputError,"热模型"):
            _validate(bad,nets)


if __name__=="__main__":
    unittest.main()
