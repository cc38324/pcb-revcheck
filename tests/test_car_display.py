"""Regression coverage for the native RK3588 carrier sample's reviewed design."""
from collections import Counter
from pathlib import Path
import sys
import unittest


ROOT=Path(__file__).resolve().parents[1]
SCRIPTS=ROOT/"examples"/"rockchip-factory"/"scripts"
NATIVE=ROOT/"skills"/"easyeda-cli-schematic"/"scripts"
sys.path[:0]=[str(SCRIPTS),str(NATIVE)]
try:
    from car_display_design import design, read_pin_table
    from circuit_input import symbol_pins
    from layout import plan
    from native import contest_lines
finally:
    # Other tests also import the schematic modules. Remove only these additions.
    sys.path.remove(str(SCRIPTS))
    sys.path.remove(str(NATIVE))


class TestCarDisplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        circuit,cls.catalog,cls.rules=design()
        cls.circuit=circuit
        cls.p={x["ref"]:x for x in circuit["parts"]}
        cls.n={r:x["nets"] for r,x in cls.p.items()}
        cls.plan=plan(circuit,cls.catalog,cls.rules)

    def test_module_full_physical_inventory(self):
        table=read_pin_table()
        for k in range(1,5):
            ref=f"J10{k}"
            p=self.p[ref]
            seen=Counter()
            for unit in p["units"]:
                seen.update(symbol_pins(self.catalog["documents"][unit["symbol"]]["rows"],unit["unit"]).keys())
            self.assertEqual(seen,Counter(map(str,range(1,101))))
            self.assertEqual(set(p["nets"])|set(p["nc"]),set(seen))
            self.assertFalse(set(p["nets"])&set(p["nc"]))
            for i in range(1,101):
                if table[k,i]=="GND":
                    self.assertEqual(p["nets"].get(str(i)),"GND",(k,i))
        self.assertTrue(all(self.n["J101"][str(i)]=="VCC_12V_SOM" for i in range(1,11)))
        self.assertIn("18",self.p["J101"]["nc"])  # VDC_MODE float, automatic power-up.
        self.assertIn("2",self.p["J102"]["nc"])   # Dedicated audio return is unused.

    def test_signal_endpoints_are_not_inferred_from_names(self):
        for a,b in [(33,1),(35,3),(39,4),(41,6),(45,7),(47,9),(51,10),(53,12)]:
            self.assertEqual(self.n["J104"][str(a)],self.n["J201"][str(b)])
        for a,b in [(23,17),(25,16),(29,20),(31,19),(35,29),(37,28),(41,23),(43,22),(47,26),(49,25)]:
            self.assertEqual(self.n["J102"][str(a)],self.n["J202"][str(b)])
        self.assertEqual(self.n["J103"]["95"],"HDMI_HPD_3V3")
        self.assertEqual(self.n["J201"]["19"],"HDMI_HPD_PORT")
        self.assertEqual(self.n["J104"]["22"],self.n["J203"]["3"])  # HOST0 D+
        self.assertEqual(self.n["J104"]["24"],self.n["J203"]["2"])  # HOST0 D-
        self.assertEqual(self.n["J103"]["66"],self.n["U6"]["4"])  # CAN2 RX
        self.assertEqual(self.n["J103"]["68"],self.n["U6"]["1"])  # CAN2 TX

    def test_power_isolation_through_assigned_components(self):
        self.assertEqual(self.n["D1"],{"2":"BENCH_FUSED","1":"VCC_12V_SOM"})
        self.assertEqual(self.n["D2"],{"2":"GND","1":"VCC_12V_SOM"})
        for ref,connector,pin in (("U3","J201","18"),("U4","J202","1"),("U5","J203","1")):
            self.assertEqual(self.n[ref]["1"],"VCC_5V")
            self.assertEqual(self.n[ref]["6"],self.n[connector][pin])
            self.assertNotEqual(self.n[ref]["6"],"VCC_5V")
        self.assertEqual({self.n["U7"][p] for p in ("1","2")},{"ACC_LED","ACC_RET"})
        self.assertEqual({self.n["U7"][p] for p in ("3","4")},{"GND","ACC_SENSE_N"})

    def test_each_function_is_paged_and_units_can_be_separated(self):
        by={}
        for pg in self.plan["pages"]:
            for b in pg["blocks"]:
                for part in b["units"]:
                    by[part["id"]]=(pg["name"],b["group"])
        self.assertEqual(by["J101/J101.PWR"][1],"input")
        self.assertEqual(by["J101/J101.DBG"][1],"debug")
        self.assertEqual(by["J104/J104.USB"][1],"usb")
        self.assertEqual(by["J104/J104.AUX1"][1],"pins2")
        self.assertEqual(len(self.plan["pages"]),10)
        self.assertGreater(self.plan["local_wires"],30)
        self.assertIn("工具生态热身赛。参赛人 陈晶",contest_lines("RK3588 车机屏幕开发板"))

    def test_duplicate_unit_mapping_is_rejected(self):
        import copy
        rules=copy.deepcopy(self.rules)
        rules["groups"][1]["unit_members"].append("J101/J101.PWR")
        with self.assertRaisesRegex(ValueError,"repeated unit assignment"):
            plan(self.circuit,self.catalog,rules)
