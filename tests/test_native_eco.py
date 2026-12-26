import json
import unittest
from pathlib import Path

from pcb_revcheck.eda import read_documents
from pcb_revcheck.native_eco import NativeEco


class NativeEcoTests(unittest.TestCase):
    def test_overrides_only_winning_record_and_preserves_following_documents(self):
        def row(kind, ident, body, ticket):
            header = {"type":kind,"ticket":ticket}
            if ident:
                header["id"] = ident
            return json.dumps(header) + "||" + json.dumps(body) + "|\n"

        pcb = row("DOCHEAD",None,{"docType":"PCB","uuid":"base"},1)
        old = row("LINE","stale",{"width":1},2)
        latest = row("LINE","stale",{"width":2},3)
        keep = row("POLY","edge",{"layerId":11},4)
        suffix = row("DOCHEAD",None,{"docType":"DEVICE","uuid":"existing"},1)
        path = Path("Base.epcb2")
        change = NativeEco(pcb+old+latest+keep+suffix,path)
        change.change(change.pcb.records["stale"],None)
        change.add("LINE","new",{"width":3})
        footprint = [("DOCHEAD",None,{"docType":"FOOTPRINT","uuid":"land"}),
                     ("META","META",{"title":"land"})]
        change.include(footprint)
        change.include(footprint)
        with self.assertRaises(ValueError):
            change.include([*footprint,("PAD","p1",{"num":"1","centerX":3.0})])
        result = change.render()
        active, docs = read_documents(result,path)
        self.assertIn(old,result)
        self.assertIn(keep,result)
        self.assertTrue(result.endswith(suffix))
        self.assertEqual([r.id for r in active.active("LINE")],["new"])
        self.assertEqual(len(docs["FOOTPRINT","land"].header_lines),1)
        self.assertEqual(active.records["new"].ticket,5)
