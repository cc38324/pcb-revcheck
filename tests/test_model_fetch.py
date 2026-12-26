import hashlib
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from pcb_revcheck.cli import main
from pcb_revcheck import model_fetch as mf


MODEL = "0123456789abcdef0123456789abcdef"


def part(code, model=MODEL):
    attrs = dict(c_etype="outline3D", uuid=model, title="test package",
                 c_origin="101,198", c_width="7", c_height="8", z="-2",
                 c_rotation="0,0,90")
    cad = dict(head=dict(x=100,y=200),shape=["PAD~1","PAD~2","SVGNODE~"+json.dumps(dict(attrs=attrs))])
    return json.dumps(dict(success=True, result=dict(lcsc=dict(number=code),
        dataStr=dict(head=dict(c_para={"Manufacturer Part":"DEMO-2","Manufacturer":"Demo"})),
        packageDetail=dict(dataStr=cad, title="DIP-2", uuid="A", owner=dict(uuid="B"))))).encode()


class SupplierModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import cadquery as cq
        except ImportError:
            raise unittest.SkipTest("install pcb-revcheck[assembly] for supplier solid checks")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"box.step"
            cq.exporters.export(cq.Workplane("XY").box(2,3,1), str(path))
            cls.step = path.read_bytes()

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cache = Path(folder.name)
        self.step_calls = 0
        self.codes = ["C10"]

        def read(url, *, body=None, limit=None):
            if url == mf.SEARCH_URL:
                self.assertEqual(body["keyword"], "DEMO-2")
                matches = [dict(componentCode=code, componentModelEn="DEMO-2") for code in self.codes]
                matches.append(dict(componentCode="C11", componentModelEn="DEMO-20"))
                return json.dumps(dict(data=dict(componentPageInfo=dict(list=matches,pages=1)))).encode()
            if url == mf.STEP_URL.format(MODEL):
                self.step_calls += 1
                return self.step
            self.assertIn(url, [mf.PART_URL.format("C10"),mf.PART_URL.format("C20")])
            return part(url.split("/")[-2])

        network = patch.object(mf, "_read", side_effect=read)
        self.net = network.start()
        self.addCleanup(network.stop)

    def test_exact_mpn_code_and_uuid_share_validated_bytes(self):
        row = mf.fetch_step("DEMO-2", self.cache)
        self.assertEqual(row["code"], "C10")
        self.assertEqual(row["model"]["origin"], [0.254,0.508])
        self.assertEqual(row["model"]["z"], -0.508)
        self.assertEqual(row["sha256"], hashlib.sha256(self.step).hexdigest())
        self.assertEqual(row["validation"], "OpenCascade solid")
        other = mf.fetch_step("C20", self.cache, expected_mpn="DEMO-2")
        self.assertEqual(row["path"], other["path"])
        self.assertEqual(self.step_calls, 1)
        with patch.object(mf, "_read", side_effect=AssertionError("must work offline")):
            self.assertEqual(mf.fetch_step(MODEL, self.cache)["path"], row["path"])
            self.assertEqual(mf.fetch_step("01234567-89AB-CDEF-0123-456789ABCDEF", self.cache)["path"], row["path"])
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(main(["model-fetch","C10","--cache",str(self.cache)]),0)
            self.assertEqual(json.loads(output.getvalue())["mpn"], "DEMO-2")

    def test_failed_refresh_preserves_previous_manifest_and_blob(self):
        row = mf.fetch_step("C10", self.cache)
        snapshot = {p:p.read_bytes() for p in self.cache.rglob("*") if p.is_file()}
        for invalid in (b"<html>404</html>", self.step[:-40], self.step.replace(
                b"MANIFOLD_SOLID_BREP", b"NOT_A_SOLID_ENTITY")):
            with self.subTest(invalid=invalid[:20]):
                self.step = invalid
                with self.assertRaises(ValueError):
                    mf.fetch_step("C10", self.cache, refresh=True)
                self.assertEqual(snapshot, {p:p.read_bytes() for p in self.cache.rglob("*") if p.is_file()})
        Path(row["path"]).write_bytes(b"corrupt")
        with self.assertRaises(ValueError):
            mf.fetch_step("C10", self.cache)
        self.step = type(self).step
        restored = mf.fetch_step("C10", self.cache, refresh=True)
        self.assertEqual(Path(restored["path"]).read_bytes(),self.step)

    def test_zero_volume_rejected_before_cache_write(self):
        import cadquery as cq
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"open.step"
            cq.exporters.export(cq.Face.makePlane(1,1),str(path))
            self.step = path.read_bytes()
        with self.assertRaises(ValueError):
            mf.fetch_step("C10", self.cache)
        self.assertFalse(list(self.cache.iterdir()))

    def test_mismatch_and_ambiguous_name_do_not_publish(self):
        self.codes.append("C20")
        with self.assertRaisesRegex(ValueError,"2 exact matches"):
            mf.fetch_step("DEMO-2",self.cache)
        with self.assertRaisesRegex(ValueError,"differs"):
            mf.fetch_step("C10",self.cache,expected_mpn="DEMO-20")
        with self.assertRaisesRegex(ValueError,"alone cannot verify"):
            mf.fetch_step(MODEL,self.cache,expected_mpn="DEMO-2")
        self.assertFalse(list(self.cache.iterdir()))
        self.assertEqual(self.step_calls,0)
