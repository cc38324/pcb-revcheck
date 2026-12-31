"""AD exports must not touch the open editor, project documents or previous handoffs."""

import io
import json
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from pcb_revcheck import export_ad as ad
from pcb_revcheck.cli import main as command
from pcb_revcheck.eda import InputError


class ExportTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.index = self.root / "Panel.beta.eprj3"
        self.write_project()
        self.work = self.root / "work"
        self.work.mkdir()
        self.opened = {"sessionId": "mine", "headless": True, "mode": "OFFLINE", "path": str(self.index)}

    def write_project(self):
        self.index.write_text(
            json.dumps(
                {
                    "profile": {
                        "pcbs": {"b": {"title": "Base"}, "m": {"title": "Main"}},
                        "sheets": {"1": {"title": "Sheet1"}, "2": {"title": "Sheet1"}},
                    }
                }
            ),
            encoding="utf8",
        )

    def test_request_keeps_same_named_sheets_on_different_boards(self):
        request = ad.export_request(self.index, self.work / "official.zip", True)
        self.assertEqual(request["sheets"], {"1": "Sheet1", "2": "Sheet1"})
        self.assertEqual(request["open"], ["m", "b"])
        self.assertEqual(request["name"], "Panel.beta")

    def test_existing_session_is_untouched(self):
        with patch.object(ad, "cli", return_value=[dict(self.opened, status="alive")]) as cli:
            with self.assertRaisesRegex(InputError, "已在编辑器打开"):
                ad.native_export(self.index, self.work)
            cli.assert_called_once_with("session", "list")

    def test_failure_closes_only_the_new_session(self):
        with patch.object(ad, "cli", side_effect=[[], self.opened, InputError("offline error"), None]) as cli:
            with self.assertRaisesRegex(InputError, "offline error"):
                ad.native_export(self.index, self.work)
            self.assertEqual(cli.call_args.args, ("session", "close", "--session", "mine"))

    def test_existing_deliveries_preserved(self):
        (self.work / "Panel.beta-AD").mkdir()
        (self.work / "Panel.beta-AD-2-original.zip").touch()
        (self.work / "Panel.beta-AD-3.zip").touch()
        self.assertEqual(ad.next_output(self.work, "Panel.beta"), self.work / "Panel.beta-AD-4")

    def simulate(self, *args):
        if args[:2] == ("session", "list"):
            return []
        if args[0] == "open":
            return self.opened
        if args[:2] == ("session", "close"):
            return None
        self.assertEqual(args[0], "invoke")
        payload = json.loads(args[args.index("--args") + 1])
        target = Path(payload["target"])
        with zipfile.ZipFile(target, "x") as z:
            z.writestr("Panel.beta/Main.PcbDoc", b"PCB")
        return {"size": target.stat().st_size, "stacks": {"Main": {"n": 4}, "Base": {"n": 2}}}

    def test_native_zip_and_stack_files(self):
        with patch.object(ad, "cli", side_effect=self.simulate):
            result = ad.native_export(self.index, self.work)
        self.assertTrue(zipfile.is_zipfile(result))
        self.assertEqual(json.loads((self.work / "Main-native.json").read_text("utf8"))["stack"], {"n": 4})

    def test_cli_preflight_and_raw_export(self):
        repo = SimpleNamespace(index=self.index, root=self.root)
        with (
            patch.object(ad, "ProjectRepo", return_value=repo),
            patch.object(ad.shutil, "which", return_value="lceda-pro"),
            patch.object(ad, "cli", side_effect=self.simulate) as cli,
            redirect_stdout(io.StringIO()),
        ):
            argv = ["export-ad", str(self.index), "--raw"]
            self.assertEqual(command([*argv, "--check"]), 0)
            cli.assert_not_called()
            self.assertFalse((self.root / "out").exists())
            self.assertEqual(command(argv), 0)
        self.assertTrue(zipfile.is_zipfile(self.root / "out/Panel.beta-AD-original.zip"))

    def test_changed_inputs_do_not_publish(self):
        repo = SimpleNamespace(index=self.index, root=self.root)

        def change(*args):
            value = self.simulate(*args)
            if args[0] == "invoke":
                self.index.write_text("{}", encoding="utf8")
            return value

        with (
            patch.object(ad, "ProjectRepo", return_value=repo),
            patch.object(ad.shutil, "which", return_value="lceda-pro"),
            patch.object(ad, "cli", side_effect=change),
            redirect_stdout(io.StringIO()),
            self.assertRaisesRegex(InputError, "已被修改"),
        ):
            ad.run(self.index, raw=True)
        self.assertFalse((self.root / "out").exists())
