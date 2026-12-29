import json
import tempfile
import unittest
from pathlib import Path

from pcb_revcheck.copper import CopperRules, check_copper, read_copper_rules
from pcb_fixture import MILS, head, net, outline, pad, place, rec, rect
from test_revcheck import run_cli


def track(ticket, key, net_name, layer, x0, y0, x1, y1, width=0.2):
    return rec("LINE", ticket, key, {
        "layerId": layer, "netName": net_name, "width": width / MILS,
        "startX": x0 / MILS, "startY": y0 / MILS, "endX": x1 / MILS, "endY": y1 / MILS,
    })


def via(ticket, key, net_name, x, y, diam=0.6, hole=0.3):
    return rec("VIA", ticket, key, {
        "netName": net_name, "centerX": x / MILS, "centerY": y / MILS,
        "viaDiameter": diam / MILS, "holeDiameter": hole / MILS,
    })


def pour(ticket, key, net_name, layer, x, y, w, h):
    return rec("POUR", ticket, key, {
        "layerId": layer, "netName": net_name, "path": rect(x, y, w, h),
    })


class CopperAuditTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.dir = Path(root.name)
        self.pcb = self.dir / "board.epcb2"
        self.rules = self.dir / "copper.toml"

    def _base_footprints(self):
        fp2 = (head("FOOTPRINT", "fp2")
               + rec("PAD", 1, "p1", pad("1", -0.5, 0, 0.6, 0.6, layer=1))
               + rec("PAD", 2, "p2", pad("2", 0.5, 0, 0.6, 0.6, layer=1))
               + rec("LINE", 3, "silk1", {
                   "layerId": 3, "width": 0.15 / MILS,
                   "startX": -0.5 / MILS, "startY": 0.7 / MILS,
                   "endX": 0.5 / MILS, "endY": 0.7 / MILS,
               }))
        fp4 = (head("FOOTPRINT", "fp4")
               + rec("PAD", 1, "q1", pad("1", 0, 0, 0.5, 0.5, layer=1))
               + rec("PAD", 2, "q2", pad("2", 0, 1.0, 0.5, 0.5, layer=1))
               + rec("PAD", 3, "q3", pad("3", 0, 3.0, 0.5, 0.5, layer=1))
               + rec("PAD", 4, "q4", pad("4", 0, 4.0, 0.5, 0.5, layer=1)))
        return fp2 + fp4

    def test_multilayer_diff_pair_bus_pour_and_decoupling_pass(self):
        layers = (
            rec("LAYER", 1, "l1", {"layerId": 1, "layerType": "TOP", "use": True})
            + rec("LAYER", 2, "l15", {"layerId": 15, "layerType": "SIGNAL", "use": True})
            + rec("LAYER", 3, "l16", {"layerId": 16, "layerType": "SIGNAL", "use": True})
            + rec("LAYER", 4, "l2", {"layerId": 2, "layerType": "BOTTOM", "use": True})
        )
        # U1 (ADC driver) at x=0, U2 (FPGA receiver) at x=12, R1 (100R terminator) at x=11.2, C1 (bypass) at x=-1.5
        text = (
            self._base_footprints()
            + head("PCB") + layers + outline(-5, -5, 30, 20)
            + place("u1", "U1", "fp4", 0, 0, ticket=10)
            + place("u2", "U2", "fp4", 12, 0, ticket=15)
            + place("r1", "R1", "fp2", 11.2, 0.5, angle=90, ticket=20)
            + place("c1", "C1", "fp2", -1.5, 3.5, angle=90, ticket=25)
            + net(30, "u1", "1", "q1", "DCO_P") + net(31, "u1", "2", "q2", "DCO_N")
            + net(32, "u1", "3", "q3", "VDD") + net(33, "u1", "4", "q4", "GND")
            + net(34, "u2", "1", "q1", "DCO_P") + net(35, "u2", "2", "q2", "DCO_N")
            + net(36, "u2", "3", "q3", "DA_P") + net(37, "u2", "4", "q4", "DA_N")
            + net(38, "r1", "1", "p1", "DCO_P") + net(39, "r1", "2", "p2", "DCO_N")
            + net(40, "c1", "1", "p1", "VDD") + net(41, "c1", "2", "p2", "GND")
            + place("u3", "U3", "fp2", 0.0, 6.5, angle=90, ticket=42)
            + net(46, "u3", "1", "p1", "DA_P") + net(47, "u3", "2", "p2", "DA_N")
            # Reference ground pours on Inner 1 (15) and Inner 2 (16) + stitching ground vias
            + pour(50, "gnd15", "GND", 15, -4, -4, 28, 18)
            + pour(51, "gnd16", "GND", 16, -4, -4, 28, 18)
            + track(52, "tg1", "GND", 1, -2.2, 4.0, 0.0, 4.0, width=0.4)
            + via(53, "vg1", "GND", -2.2, 4.0)
            + via(54, "vg2", "GND", 5.0, 5.2)
            + via(55, "vg3", "GND", 9.0, 2.2)
            # VDD rail (wide)
            + track(56, "tv1", "VDD", 1, -1.5, 3.0, 0.0, 3.0, width=0.4)
            # DCO pair on Top (layer 1): 0 -> 11.2 -> 12.0 (12.0 mm each)
            + track(60, "tdp1", "DCO_P", 1, 0, 0, 11.2, 0, width=0.2)
            + track(61, "tdp2", "DCO_P", 1, 11.2, 0, 12.0, 0, width=0.2)
            + track(62, "tdn1", "DCO_N", 1, 0, 1.0, 11.2, 1.0, width=0.2)
            + track(63, "tdn2", "DCO_N", 1, 11.2, 1.0, 12.0, 1.0, width=0.2)
            # DA pair transitions Top -> Bottom via symmetric vias near vg2/vg3, then back to Top (13.0 mm each)
            + track(70, "tap1", "DA_P", 1, 0.0, 6.0, 5.0, 6.0, width=0.2)
            + via(71, "vap1", "DA_P", 5.0, 6.0)
            + track(72, "tap2", "DA_P", 2, 5.0, 6.0, 9.0, 3.0, width=0.2)
            + via(73, "vap2", "DA_P", 9.0, 3.0)
            + track(74, "tap3", "DA_P", 1, 9.0, 3.0, 12.0, 3.0, width=0.2)
            + track(76, "tan1", "DA_N", 1, 0.0, 7.0, 5.0, 7.0, width=0.2)
            + via(77, "van1", "DA_N", 5.0, 7.0)
            + track(78, "tan2", "DA_N", 2, 5.0, 7.0, 9.0, 4.0, width=0.2)
            + via(79, "van2", "DA_N", 9.0, 4.0)
            + track(80, "tan3", "DA_N", 1, 9.0, 4.0, 12.0, 4.0, width=0.2)
        )
        self.pcb.write_text(text, encoding="utf8")
        self.rules.write_text("""
[copper]
min_clearance_mm = 0.15
min_track_width_mm = 0.18
ground_nets = ["GND"]
min_silk_pad_mm = 0.10

[[copper.diff_pairs]]
name = "DCO"
positive = "DCO_P"
negative = "DCO_N"
group = "lvds"
receiver = "U2"
terminator = "R*"
max_skew_mm = 0.1
max_vias_per_leg = 0
max_termination_mm = 1.0
min_ground_coverage = 0.95

[[copper.diff_pairs]]
name = "DA"
positive = "DA_P"
negative = "DA_N"
group = "lvds"
max_skew_mm = 0.1
max_vias_per_leg = 2
min_any_ground_coverage = 0.95
max_return_via_mm = 2.0

[[copper.buses]]
name = "lvds"
reference = "DCO"
max_skew_mm = 4.0

[[copper.rails]]
net = "VDD"
endpoints = ["U1.3", "C1.1"]
min_width_mm = 0.35
target_width_mm = 0.35
max_narrow_mm = 0.0

[[copper.decoupling]]
ic = "U1"
nets = ["VDD"]
max_power_mm = 3.0
max_return_mm = 2.0
""", encoding="utf8")
        res = run_cli("copper", self.pcb, "--rules", self.rules, "--json")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        payload = json.loads(res.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["pads"], 14)
        self.assertEqual(payload["open_links"], [])
        self.assertEqual(len(payload["diff_pairs"]), 2)
        self.assertAlmostEqual(payload["diff_pairs"][0]["termination_mm"], 0.8)
        self.assertEqual(payload["diff_pairs"][0]["adjacent_ground_coverage"], 1.0)
        self.assertEqual(payload["diff_pairs"][1]["adjacent_ground_coverage"], 1.0)
        self.assertAlmostEqual(payload["diff_pairs"][1]["vs_reference_mm"], 1.0)
        self.assertAlmostEqual(payload["diff_pairs"][1]["return_via_mm"], 1.8)
        self.assertTrue(payload["decoupling"][0]["passed"])

        # Also verify invocation through the easyeda-project-factory Skill launcher
        from importlib.util import module_from_spec, spec_from_file_location
        launcher_path = Path(__file__).resolve().parents[1] / "skills" / "easyeda-project-factory" / "scripts" / "eda_factory.py"
        spec = spec_from_file_location("eda_factory", launcher_path)
        mod = module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertEqual(mod.run(["copper", str(self.pcb), "--rules", str(self.rules)]), 0)

    def test_detects_open_net_clearance_orphan_dangling_skew_and_silk(self):
        # Two parts with an unrouted net, a foreign track cutting too close, an orphan stub,
        # a dangling via, and silkscreen crossing a pad (until layerIdReplacements moves it to assembly).
        fp_bad_silk = (
            head("FOOTPRINT", "fpsilk")
            + rec("PAD", 1, "s1", pad("1", 0, 0, 0.8, 0.8, layer=1))
            + rec("LINE", 2, "ink", {
                "layerId": 3, "width": 0.15 / MILS,
                "startX": -0.6 / MILS, "startY": 0, "endX": 0.6 / MILS, "endY": 0,
            })
        )
        text = (
            self._base_footprints() + fp_bad_silk
            + head("PCB") + outline(-5, -5, 30, 20)
            + place("a", "U1", "fp2", 0, 0, ticket=10)
            + place("b", "U2", "fp2", 8, 0, ticket=15)
            + place("s", "R9", "fpsilk", 0, 5, ticket=20)
            + net(30, "a", "1", "p1", "SIG_P") + net(31, "a", "2", "p2", "SIG_N")
            + net(32, "b", "1", "p1", "SIG_P") + net(33, "b", "2", "p2", "SIG_N")
            + net(34, "s", "1", "s1", "OPEN_SIG")
            + place("s2", "R10", "fp2", 6, 5, ticket=35)
            + net(39, "s2", "1", "p1", "OPEN_SIG")
            # SIG_P connected (length 8.0), SIG_N routed with huge detour (length 12.0) + dangling via
            + track(40, "tp", "SIG_P", 1, -0.5, 0, 7.5, 0, width=0.2)
            + track(41, "tn1", "SIG_N", 1, 0.5, 0, 0.5, -2.0, width=0.2)
            + track(42, "tn2", "SIG_N", 1, 0.5, -2.0, 8.5, -2.0, width=0.2)
            + track(43, "tn3", "SIG_N", 1, 8.5, -2.0, 8.5, 0, width=0.2)
            + via(44, "vdang", "SIG_P", 3.0, 0.0)
            # Foreign track encroaching within 0.05 mm of SIG_P
            + track(45, "tbad", "OTHER", 1, 4.0, 0.22, 5.0, 0.22, width=0.2)
        )
        self.pcb.write_text(text, encoding="utf8")
        self.rules.write_text("""
[copper]
min_clearance_mm = 0.18
min_silk_pad_mm = 0.12

[[copper.diff_pairs]]
name = "SIG"
positive = "SIG_P"
negative = "SIG_N"
max_skew_mm = 0.5
min_ground_coverage = 0.5
""", encoding="utf8")
        report = check_copper(self.pcb, rules=read_copper_rules(self.rules))
        codes = {issue.code for issue in report.issues}
        self.assertEqual(codes, {
            "OPEN_NET", "ORPHAN_COPPER", "DANGLING_VIA", "COPPER_CLEARANCE",
            "SILK_PAD_CLEARANCE", "DIFF_SKEW", "DIFF_VIA_MISMATCH", "DIFF_REFERENCE_GROUND",
        })

        # Moving R9's silk outline to Top Assembly via native layerIdReplacements clears SILK_PAD_CLEARANCE
        remapped = text.replace(
            json.dumps({"x": 0.0, "y": 5 / MILS, "angle": 0, "layerId": 1}),
            json.dumps({"x": 0.0, "y": 5 / MILS, "angle": 0, "layerId": 1, "layerIdReplacements": {"3": 9, "4": 10}}),
        )
        self.pcb.write_text(remapped, encoding="utf8")
        report2 = check_copper(self.pcb, rules=read_copper_rules(self.rules))
        self.assertNotIn("SILK_PAD_CLEARANCE", {issue.code for issue in report2.issues})

    def test_invalid_rules_return_exit_code_2(self):
        self.pcb.write_text(self._base_footprints() + head("PCB") + outline(), encoding="utf8")
        for bad in (
            "[other]\nx = 1\n",
            "[copper]\nmin_clearance_mm = -0.1\n",
            "[copper]\n[[copper.diff_pairs]]\nname='A'\npositive='P'\nnegative='P'\n",
            "[copper]\n[[copper.buses]]\nname='g'\nreference='missing'\n",
            "[copper]\n[[copper.rails]]\nnet='V'\nmax_narrow_mm=1.0\n",
        ):
            self.rules.write_text(bad, encoding="utf8")
            self.assertEqual(run_cli("copper", self.pcb, "--rules", self.rules).returncode, 2)


if __name__ == "__main__":
    unittest.main()
