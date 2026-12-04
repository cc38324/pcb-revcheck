import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from pcb_revcheck.eda import InputError, read_pcb
from pcb_revcheck.review import Change, compare

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/revcheck"
BEFORE = FIXTURE / "before"
AFTER = FIXTURE / "after"
EXPECTED = FIXTURE / "expected.json"


def run_cli(*args):
    return subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "pcb_revcheck", *(str(arg) for arg in args)],
        cwd=ROOT, capture_output=True, encoding="utf-8", check=False,
    )


def row(kind, ticket, key, body):
    header = {"type": kind, "ticket": ticket}
    if key is not None:
        header["id"] = key
    return json.dumps(header) + "||" + json.dumps(body) + "|\n"


def head(client, doc_type="PCB"):
    return row("DOCHEAD", 1, None, {"docType": doc_type, "uuid": "demo-pcb", "client": client})


def mapping_id(part="res-before", pad="2"):
    return json.dumps(["PAD_NET", part, pad, "pad-" + pad])


class ReviewTests(unittest.TestCase):
    def test_resaved_ids_and_old_tickets_do_not_create_spurious_diff(self):
        self.assertEqual(read_pcb(BEFORE).nets[("R1", "2")], "LED_A")
        self.assertEqual(compare(read_pcb(BEFORE), read_pcb(AFTER)), (
            Change("R1", "2", "LED_A", "LED_PWM"),
        ))

    def test_cli_checks_all_three_outcomes_and_does_not_write_inputs(self):
        snapshots = {p: hashlib.sha256(p.read_bytes()).digest()
                     for root in (BEFORE, AFTER) for p in root.rglob("*") if p.is_file()}
        for args, code in (
            ((BEFORE, BEFORE), 0),
            ((BEFORE / "demo.eprj3", AFTER / "demo.eprj3", "--expect", EXPECTED), 0),
            ((BEFORE, AFTER), 1),
            ((BEFORE, BEFORE, "--expect", EXPECTED), 1),
            ((BEFORE, FIXTURE / "no-such-project"), 2),
        ):
            with self.subTest(args=args):
                result = run_cli(*args, "--json")
                self.assertEqual(result.returncode, code, (result.stdout, result.stderr))
                if code == 2:
                    self.assertIn("无法验收", result.stderr)
                else:
                    report = json.loads(result.stdout)
                    self.assertEqual(report["ok"], code == 0)
        self.assertEqual(snapshots, {p: hashlib.sha256(p.read_bytes()).digest() for p in snapshots})

    def test_unexpected_and_missing_are_independent(self):
        wrong = [{"ref": "R1", "pad": "2", "before": "LED_A", "after": "OTHER"}]
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "expected.json"
            path.write_text(json.dumps(wrong), encoding="utf-8")
            result = run_cli(BEFORE, AFTER, "--expect", path, "--json")
        self.assertEqual(result.returncode, 1, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["unexpected"][0]["after"], "LED_PWM")
        self.assertEqual(report["missing"], wrong)

    def test_multiboard_requires_selection(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary) / "project"
            shutil.copytree(BEFORE, project)
            shutil.copyfile(project / "pcb/PCB1.epcb2", project / "pcb/PCB2.epcb2")
            with self.assertRaisesRegex(InputError, "--board"):
                read_pcb(project)
            self.assertEqual(read_pcb(project, "PCB1").nets, read_pcb(BEFORE).nets)

    def test_same_ticket_uses_larger_v3_client_and_skips_library_documents(self):
        src = (BEFORE / "pcb/PCB1.epcb2").read_text(encoding="utf-8")
        src += head("dem", "FOOTPRINT") + row("PAD_NET", 200, mapping_id(), {"padNet": "LIB"})
        src += head("z") + row("PAD_NET", 50, mapping_id(), {"padNet": "LARGER"})
        src += head("a") + row("PAD_NET", 50, mapping_id(), {"padNet": "SMALLER"})
        with tempfile.TemporaryDirectory() as temporary:
            pcb = Path(temporary) / "Test.epcb2"
            pcb.write_text(src, encoding="utf-8")
            self.assertEqual(read_pcb(pcb).nets[("R1", "2")], "LARGER")

    def test_later_kind_reusing_an_id_retires_the_previous_primitive(self):
        src = (BEFORE / "pcb/PCB1.epcb2").read_text(encoding="utf-8")
        src += row("ATTR", 200, mapping_id(), {"key": "Other"}).rstrip("|\n")
        with tempfile.TemporaryDirectory() as temporary:
            pcb = Path(temporary) / "Test.epcb2"
            pcb.write_text(src, encoding="utf-8")
            self.assertNotIn(("R1", "2"), read_pcb(pcb).nets)

    def test_deleted_assignment_is_not_revived_by_an_earlier_record(self):
        src = (BEFORE / "pcb/PCB1.epcb2").read_text(encoding="utf-8")
        src += row("PAD_NET", 100, mapping_id(), "").replace('||""|', '||""')
        src += row("PAD_NET", 99, mapping_id(), {"padNet": "OLD"})
        with tempfile.TemporaryDirectory() as temporary:
            pcb = Path(temporary) / "Test.epcb2"
            pcb.write_text(src, encoding="utf-8")
            self.assertEqual(compare(read_pcb(BEFORE), read_pcb(pcb)), (
                Change("R1", "2", "LED_A", None),
            ))

    def test_broken_record_is_reported_with_line(self):
        with tempfile.TemporaryDirectory() as temporary:
            pcb = Path(temporary) / "Broken.epcb2"
            pcb.write_text(head("demo") + '{"type":"PAD_NET"}||{"unfinished":|\n', encoding="utf-8")
            with self.assertRaisesRegex(InputError, "第 2 行"):
                read_pcb(pcb)

    def test_compound_id_and_value_can_include_the_record_delimiter(self):
        src = (BEFORE / "pcb/PCB1.epcb2").read_text(encoding="utf-8")
        src += row("PAD_NET", 100, mapping_id(pad="a||b"), {"padNet": "C||D"})
        with tempfile.TemporaryDirectory() as temporary:
            pcb = Path(temporary) / "Test.epcb2"
            pcb.write_text(src, encoding="utf-8")
            self.assertEqual(read_pcb(pcb).nets[("R1", "a||b")], "C||D")


if __name__ == "__main__":
    unittest.main()
