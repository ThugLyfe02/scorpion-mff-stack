import tempfile
import unittest
from pathlib import Path
from institutional.research.health_contract import admit, hash_object, seal, verify

KEY=b"transport-fixture-not-real-key-123456"
NOW=1_770_000_000_000_000_000

def payload(receipt="a"*64):
    result={"schema":1,"type":"institutional-research-health","receipt":receipt,
            "status":"RESEARCH_COMPLETE_NOT_QUALIFIED","component_count":6,"execution_authority":False}
    result["digest"]=hash_object(result)
    return result

class ContractTests(unittest.TestCase):
    def test_valid_and_duplicate(self):
        data=seal(payload(),KEY,NOW)
        self.assertEqual(verify(data,KEY,NOW),payload())
        with tempfile.TemporaryDirectory() as root:
            inbox=Path(root)/"inbox.db"
            self.assertEqual(admit(inbox,data,KEY,NOW)["state"],"accepted")
            self.assertEqual(admit(inbox,data,KEY,NOW)["state"],"duplicate")
    def test_non_authority_and_schema(self):
        for change in ({"execution_authority":True},{"symbol":"SPY"},{"status":"TRADE"},{"component_count":True}):
            with self.subTest(change=change),self.assertRaises((ValueError,PermissionError)):
                seal({**payload(),**change},KEY,NOW)
    def test_tamper_and_stale(self):
        data=seal(payload(),KEY,NOW)
        with self.assertRaises(PermissionError):
            verify({**data,"issued_ns":NOW+1},KEY,NOW+1)
        with self.assertRaises(PermissionError):
            verify(data,KEY,NOW+25*3600*10**9)
        with self.assertRaises(PermissionError):
            verify(data,b"x"*32,NOW)
    def test_rollback(self):
        with tempfile.TemporaryDirectory() as root:
            inbox=Path(root)/"inbox.db"
            admit(inbox,seal(payload(),KEY,NOW),KEY,NOW)
            with self.assertRaises(PermissionError):
                admit(inbox,seal(payload("b"*64),KEY,NOW-1),KEY,NOW)
            self.assertEqual(admit(inbox,seal(payload("b"*64),KEY,NOW+1),KEY,NOW+1)["state"],"accepted")

if __name__=="__main__":
    unittest.main()
