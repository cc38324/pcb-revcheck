import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from pcb_revcheck.dfm import FabRules, GroundException, check_board, read_rules
from pcb_fixture import MILS, head, net, outline, pad, place, rec, rect
from test_revcheck import ROOT, run_cli


def copper(name, mode, *, default=True, layer_table=None, ticket=111):
    content = layer_table or [{"layerId": 1, "connType": mode, "spoSpac": 10, "spoWidth": 0}]
    return rec("RULE", ticket, json.dumps(["RULE", "COPPER", name]), {
        "ruleState": "DEFAULT" if default else "USER",
        "ruleContext": {"sglPad": {"content": content}, "mulPad": {"content": content}},
    })


def selector(kind, target, name, ticket=112):
    return rec("RULE_SELECTOR", ticket, json.dumps(["RULE_SELECTOR", [kind, target]]),
               {"ruleKeyValue": {"COPPER": name}})


def design(distance=4.9, *, mode=None, side=2, outline_on=True, body=False):
    extra = {"connectMode": mode, "spokeSpace": 10, "spokeWidth": 10} if mode else {}
    text = (head("FOOTPRINT", "dip") + rec("PAD", 1, "th1", pad(drill=0.8, width=2, height=2, **extra))
            + rec("PAD", 2, "th2", pad("2", -3, 0, drill=1, width=2, height=2))
            + head("FOOTPRINT", "chip")
            + rec("PAD", 1, "smd1", pad(width=1, height=1))
            + rec("PAD", 2, "key", pad("KEY", 0, -2, drill=0.8, plated=False)))
    if body:
        text += rec("POLY", 3, "shape", {"layerId": 48, "path": rect(-2, -1, 3, 2)})
    # A DIP copper radius of 1 mm and an SMT radius of 0.5 mm.
    text += (head("PCB") + place("u", "U1", "dip", 0, 0)
             + place("r", "R1", "chip", distance + 1.5, 0, side=side, ticket=4)
             + net(7, "u", "1", "th1", "GND"))
    if outline_on:
        text += outline()
    return text


def pour(net="GND", key="p-top", layer=1, ticket=110, path=None):
    return rec("POUR", ticket, key, {"netName": net, "layerId": layer, "path": path or rect(-2, -2, 4, 4)})


class DfmTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.board = Path(tmp.name) / "PCB1.epcb2"

    def read(self, text, rules=None):
        self.board.write_text(text, encoding="utf-8")
        return check_board(self.board, rules=rules)

    def test_documented_default_rule_file_matches_builtin_defaults(self):
        self.assertEqual(read_rules(ROOT / "tests/fixtures/dfm/defaults.toml"), FabRules())

    def test_dip_distance_errors_below_5mm_and_exactly_5_passes(self):
        bad = self.read(design(4.9))
        problem, = bad.issues
        self.assertEqual((problem.code, problem.subject, problem.other), ("DIP_SMD_CLEARANCE", "U1.1", "R1"))
        self.assertEqual(problem.measured_mm, 4.9)
        self.assertEqual(problem.limit_mm, 5.0)
        self.assertEqual(bad.dip_pins_checked, 2)
        self.assertEqual(bad.holes, {"PTH": 2, "NPTH": 1, "VIA": 0})
        self.assertTrue(self.read(design(5.0)).ok)
        self.assertTrue(self.read(design(5.1)).ok)

    def test_dip_uses_component_shape_and_optional_solder_side(self):
        self.assertEqual(self.read(design(5.5, side=1, body=True)).issues[0].measured_mm, 4.0)
        rules = replace(FabRules(), dip_smd_side="solder")
        self.assertTrue(self.read(design(4, side=1), rules).ok)
        self.assertFalse(self.read(design(4, side=2), rules).ok)

    def test_thermal_inherits_per_layer_and_check_does_not_use_pour_other_net(self):
        text = design(6) + pour() + pour(key="p-bottom", layer=2, ticket=113) + pour(net="AGND", key="other")
        text += copper("base", "DIVERGENCE", layer_table=[
            {"layerId": 1, "connType": "DIVERGENCE", "spoSpac": 10, "spoWidth": 0},
            {"layerId": 2, "connType": "DIRECT"},
        ])
        result = self.read(text)
        self.assertEqual(result.ground_connections_checked, 2)
        issue, = result.issues
        self.assertEqual((issue.code, issue.subject, issue.layer, issue.other),
                         ("GROUND_THERMAL_RELIEF", "U1.1", 2, "p-bottom"))

    def test_thermal_pad_overrides_rule_and_pour_overrides_net(self):
        rules = (copper("base", "DIRECT")
                 + copper("relieved", "DIVERGENCE", default=False, ticket=114)
                 + selector("NET", "GND", "base")
                 + selector("POUR", "p-top", "relieved", 115))
        self.assertTrue(self.read(design(6) + pour() + rules).ok)
        result = self.read(design(6, mode="DIRECT") + pour() + rules)
        self.assertIn("直连", result.issues[0].message)
        self.assertTrue(self.read(design(6, mode="DIVERGENCE") + pour() + copper("x", "DIRECT")).ok)

    def test_ground_no_rule_is_reported_but_void_and_unpoured_pads_are_not_claimed(self):
        result = self.read(design(6) + pour())
        self.assertIn("找不到", result.issues[0].message)
        no_touch = pour(path=[rect(-2, -2, 4, 4), rect(-1.25, -1.25, 2.5, 2.5)])
        self.assertEqual(self.read(design(6) + no_touch).ground_connections_checked, 0)
        self.assertEqual(self.read(design(6)).ground_connections_checked, 0)

    def test_ground_exception_only_targets_one_instance_pad_and_layer(self):
        # Two same-net pads on the same component plus another instance of its footprint.
        text = (design(6, mode="DIRECT")
                + place("u2", "U2", "dip", 5, 0, ticket=12)
                + net(15, "u", "2", "th2", "GND")
                + net(16, "u2", "1", "th1", "GND")
                + pour(path=rect(-5, -2, 13, 4))
                + pour(key="p-bottom", layer=2, ticket=113, path=rect(-1.5, -2, 3, 4))
                + copper("base", "DIRECT"))
        ex = GroundException("U1", "1", "GND", 1, "指南 §4.3.2，验证样件")
        r = self.read(text, replace(FabRules(), ground_exceptions=(ex,), dip_smd_mm=0))
        self.assertEqual(r.ground_connections_checked, 4)
        self.assertEqual(
            {(x.code, x.subject, x.layer) for x in r.issues},
            {("GROUND_THERMAL_RELIEF", "U1.1", 2), ("GROUND_THERMAL_RELIEF", "U1.2", 1),
             ("GROUND_THERMAL_RELIEF", "U2.1", 1)},
        )
        used, = r.ground_exceptions_applied
        self.assertEqual((used.pour, used.reason, used.ref, used.layer), ("p-top", ex.reason, "U1", 1))

    def test_stale_or_unproven_exception_is_a_failure(self):
        text = design(6) + pour() + copper("base", "DIVERGENCE")
        ex = GroundException("U1", "1", "GND", 1, "验证直连")
        for value, expected in [
            (ex, "GROUND_EXCEPTION_MODE"),
            (replace(ex, ref="U9"), "GROUND_EXCEPTION_TARGET"),
            (replace(ex, pad="2"), "GROUND_EXCEPTION_TARGET"),
            (replace(ex, net="AGND"), "GROUND_EXCEPTION_TARGET"),
            (replace(ex, layer=2), "GROUND_EXCEPTION_NO_POUR"),
        ]:
            with self.subTest(value=value):
                report = self.read(text, replace(FabRules(), ground_exceptions=(value,)))
                self.assertEqual([i.code for i in report.issues], [expected])
                self.assertEqual(report.ground_exceptions_applied, ())
        self.assertFalse(self.read(design(6, mode="NONE") + pour(), replace(FabRules(), ground_exceptions=(ex,))).ok)

    def test_scope_loads_from_toml_and_rejects_wildcard_duplicate_and_missing_reason(self):
        text = design(6) + pour() + copper("base", "DIRECT")
        config = self.board.with_suffix(".toml")
        self.board.write_text(text, encoding="utf-8")
        scope = '\n[[dfm.ground_exceptions]]\nref = "U1"\npad = "1"\nnet = "GND"\nlayer = 1\nreason = "指南取证"\n'
        config.write_text("[dfm]" + scope, encoding="utf-8")
        actual = run_cli("dfm", self.board, "--rules", config, "--json")
        self.assertEqual(actual.returncode, 0, actual.stderr)
        use = json.loads(actual.stdout)["ground_exceptions_applied"]
        self.assertEqual([(x["pad"], x["reason"]) for x in use], [("1", "指南取证")])
        for invalid in (scope.replace("U1", "U*"), scope + scope, scope.split("reason")[0],
                        scope.replace("layer = 1", "layer = 7"), scope.replace('"GND"', '"VCC"')):
            config.write_text("[dfm]" + invalid, encoding="utf-8")
            self.assertEqual(run_cli("dfm", self.board, "--rules", config).returncode, 2)

    def test_drill_annular_and_board_edge_fail_independently(self):
        text = (head("PCB") + outline(0, 0, 10, 10)
                + rec("PAD", 1, "p", pad("H1", 0.6, 5, width=1.3, height=1.3, drill=1.2))
                + rec("FILL", 2, "n", {"layerId": 12, "path": [["CIRCLE", 120, 120, 5]]})
                + rec("VIA", 3, "v", {"centerX": 220, "centerY": 120, "holeDiameter": 4, "viaDiameter": 7}))
        result = self.read(text)
        self.assertEqual(result.holes, {"PTH": 1, "NPTH": 1, "VIA": 1})
        got = {(i.code, i.subject): i.measured_mm for i in result.issues}
        self.assertEqual(got["ANNULAR_RING", "H1"], 0.05)
        self.assertEqual(got["HOLE_BOARD_EDGE", "H1"], 0.0)
        self.assertEqual(got["PAD_BOARD_EDGE", "H1"], -0.05)
        self.assertIn(("MIN_DRILL", "NPTH n/1"), got)
        self.assertIn(("MIN_DRILL", "VIA v"), got)
        self.assertIn(("ANNULAR_RING", "VIA v"), got)

    def test_report_codes_and_revision_gate_leave_original_unchanged(self):
        self.board.write_text(design() + pour() + copper("base", "DIRECT"), encoding="utf-8")
        before = self.board.read_bytes()
        result = run_cli("dfm", self.board, "--json")
        self.assertEqual(result.returncode, 1, result.stderr)
        report = json.loads(result.stdout)
        self.assertFalse(report["ok"])
        self.assertCountEqual([i["code"] for i in report["issues"]], ["DIP_SMD_CLEARANCE", "GROUND_THERMAL_RELIEF"])
        combined = run_cli(self.board, self.board, "--dfm", "--json")
        self.assertEqual(combined.returncode, 1, combined.stderr)
        self.assertEqual(json.loads(combined.stdout)["dfm"], report)
        self.assertEqual(self.board.read_bytes(), before)
        self.assertEqual(run_cli(self.board, self.board).returncode, 0)

    def test_rules_override_and_invalid_input_exit_codes(self):
        self.board.write_text(design() + pour() + copper("base", "DIRECT"), encoding="utf-8")
        config = self.board.with_suffix(".toml")
        config.write_text("[dfm]\nground_nets = []\ndip_smd_mm = 4.5\n", encoding="utf-8")
        result = run_cli("dfm", self.board, "--rules", config, "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(json.loads(result.stdout)["ok"])
        config.write_text("[dfm]\ndip_smd_mm = nan\n", encoding="utf-8")
        self.assertEqual(run_cli("dfm", self.board, "--rules", config).returncode, 2)
        self.assertEqual(run_cli("dfm", self.board.with_suffix(".invalid")).returncode, 2)
        self.assertEqual(self.read(design(6, outline_on=False)).issues[0].code, "BOARD_OUTLINE")
