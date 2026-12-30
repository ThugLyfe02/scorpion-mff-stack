import concurrent.futures
import hashlib
import json
import math
import tempfile
import threading
import time
import unittest
from dataclasses import asdict,replace
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from institutional.evidence import digest
from institutional.research.native_dbn import decode,reconcile,csv_bytes
from institutional.research.custody import EnrollmentAuthority,AuthorityClient,envelope,verify_envelope,serve
from institutional.research.qualification_stats import familywise_training,verified_alpha_half_life
from institutional.research.calibration import implied_vol,fit_quotes,margin_comparison
from institutional.research.risk import european,Position,Scenario,stress_portfolio
from institutional.research.broker_evidence import reconcile as reconcile_broker
from institutional.research.compounding import LearningLedger
from institutional.research.storage_benchmark import benchmark
from institutional.research.campaign import execute
from institutional.research.contracts import sign
from institutional.research.tournament import Candidate
from test_institutional_research import Fixture,BASE,GRID,END,KEY,STREAM

def native_bytes(count=60,flags=None):
    import databento_dbn as d
    m=d.Metadata(dataset="GLBX.MDP3",start=BASE,end=END,stype_in=d.SType.RAW_SYMBOL,
                 stype_out=d.SType.INSTRUMENT_ID,schema=d.Schema.MBP_1,symbols=["SYNTH_A","SYNTH_B"])
    rows=[]
    for i in range(count):
        for inst,multiplier in ((101,1),(102,2)):
            t=BASE+i*GRID;mid=int((100+i*multiplier)*1e9)
            rows.append(bytes(d.MBP1Msg(1,inst,t,mid,1,d.Action.ADD,d.Side.BID,0,t+1,
                flags=(flags if not i and inst==101 and flags is not None else 128),sequence=i,
                levels=d.BidAskPair(mid-1_000_000,mid+1_000_000,20,20,1,1))))
    return m.encode()+b"".join(rows)


def definitions():
    return [dict(publisher_id=1,instrument_id=i,symbol=s,start_ns=BASE-1,end_ns=END)
            for i,s in [(101,"SYNTH_A"),(102,"SYNTH_B")]]


class FrontierTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.signer=Ed25519PrivateKey.generate()
        self.worker=Ed25519PrivateKey.generate()

    def test_native_binary_and_compression(self):
        import zstandard
        raw=native_bytes()
        rows=decode(raw,definitions(),dataset="GLBX.MDP3",modeled_delay_ns=1)
        self.assertEqual(len(rows),120)
        self.assertEqual(rows[0].available_ns,BASE+2)
        self.assertEqual(rows[0].bid_nano,99_999_000_000)
        compressed=zstandard.ZstdCompressor().compress(raw)
        report=reconcile(compressed,definitions(),rows,dataset="GLBX.MDP3",modeled_delay_ns=1)
        self.assertTrue(report["native_dbn_equivalence_verified"])
        self.assertFalse(report["external_completeness_verified"])
        with self.assertRaises(ValueError):
            decode(compressed[:-1],definitions(),dataset="GLBX.MDP3",modeled_delay_ns=1)
        with self.assertRaises(ValueError):
            decode(raw[:-1],definitions(),dataset="GLBX.MDP3",modeled_delay_ns=1)
        with self.assertRaisesRegex(ValueError,"disagree"):
            reconcile(raw,definitions(),(replace(rows[0],bid_nano=1),*rows[1:]),
                      dataset="GLBX.MDP3",modeled_delay_ns=1)

    def test_native_flags_and_dataset(self):
        with self.assertRaises(ValueError):
            decode(native_bytes(flags=136),definitions(),dataset="GLBX.MDP3",modeled_delay_ns=1)
        rows=decode(native_bytes(flags=132),definitions(),dataset="GLBX.MDP3",modeled_delay_ns=1)
        self.assertEqual(rows[0].kind,"GAP")
        rows=decode(native_bytes(flags=0),definitions(),dataset="GLBX.MDP3",modeled_delay_ns=1)
        self.assertEqual(rows[0].kind,"WITHDRAW")
        with self.assertRaises(ValueError):
            decode(native_bytes(),definitions(),dataset="XNAS.ITCH",modeled_delay_ns=1)

    def authority(self):
        return EnrollmentAuthority(self.root/"authority.sqlite",self.signer,
            {"worker":self.worker.public_key()},{("GLBX.MDP3",1,101):"asset-A",("XNAS.ITCH",2,999):"asset-A",
                                                  ("SYNTHETIC",1,101):"asset-A"})

    def req(self,nonce,dataset="GLBX.MDP3",publisher=1,instrument=101):
        return envelope(dict(worker="worker",nonce=nonce,dataset=dataset,publisher=publisher,instrument=instrument,
                    start_ns=BASE,split_ns=BASE+30*GRID,end_ns=END,plan="b"*64,issued_ns=time.time_ns()),
                        self.worker,"reserve-research")

    def test_cross_worker_atomic_and_alias(self):
        authority=self.authority()
        def reserve(i):
            try:
                return authority.reserve(self.req(f"{i:064x}"),time.time_ns())
            except PermissionError: return None
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            receipts=list(pool.map(reserve,range(16)))
        self.assertEqual(sum(r is not None for r in receipts),1)
        ticket=next(r for r in receipts if r)
        self.assertEqual(verify_envelope(ticket,self.signer.public_key(),"research-enrollment")["asset"],"asset-A")
        with self.assertRaises(PermissionError):
            self.authority().reserve(self.req("f"*64,"XNAS.ITCH",2,999),time.time_ns())
        with self.assertRaises(PermissionError):
            verify_envelope(ticket,self.worker.public_key(),"research-enrollment")

    def test_full_native_campaign_with_authority(self):
        f=Fixture(self.root)
        raw=native_bytes()
        f.raw.write_bytes(raw)
        f.normalized.write_bytes(csv_bytes(decode(raw,definitions(),dataset="GLBX.MDP3",modeled_delay_ns=1)))
        h=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
        f.grant.update(dataset="GLBX.MDP3",usage="private-historical-research")
        f.capture.update(dataset="GLBX.MDP3",raw_sha256=h(f.raw),normalized_sha256=h(f.normalized),
                         clock_mode="historical-venue-receive-plus-modeled-delay")
        (self.root/"grant.json").write_text(json.dumps({"grant":f.grant,"mac":sign(f.grant,KEY)}))
        (self.root/"capture.json").write_text(json.dumps({"capture":f.capture,"mac":sign(f.capture,KEY)}))
        with self.assertRaises(PermissionError):
            execute(self.root,f.plan(),KEY,now_ns=END)
        with self.assertRaises(PermissionError):
            execute(self.root,f.plan(),KEY,now_ns=END,native_delay_ns=1)
        srv=serve(self.authority())
        thread=threading.Thread(target=srv.serve_forever,daemon=True);thread.start()
        self.addCleanup(srv.server_close);self.addCleanup(srv.shutdown)
        client=AuthorityClient(f"http://127.0.0.1:{srv.server_port}","worker",self.worker,self.signer.public_key())
        health=execute(self.root,f.plan(),KEY,now_ns=END,native_delay_ns=1,authority=client,verify_gs=True)
        self.assertEqual(health["component_count"],7)
        self.assertFalse(health["execution_authority"])
        files=list(self.root.glob("*.authority.json"))
        self.assertEqual(len(files),1)
        completion=json.loads(files[0].read_text())
        bundle=json.loads((self.root/(files[0].name.removesuffix(".authority.json")+".json")).read_text())
        from institutional.research.post_campaign import qualify
        broker,reviewer,proposal=[Ed25519PrivateKey.generate() for _ in range(3)]
        chosen=next(c for c in f.candidates if c.name==bundle["components"]["tournament"]["selected"])
        intents=[dict(client_id="i",symbol="SYNTH_A",side="BUY",quantity="1",
            submitted_ns=BASE,benchmark_price="100")]
        paper=envelope(dict(account="paper",campaign=bundle["receipt"],mode="PAPER",observed_ns=BASE+3,intent_root=digest(intents),
              source_receipt="b"*64,coverage_complete=True,
              orders=[dict(client_id="i",broker_id="b",symbol="SYNTH_A",side="BUY",quantity="1",filled_quantity="1",status="FILLED")],
              fills=[dict(fill_id="fill",broker_id="b",symbol="SYNTH_A",side="BUY",quantity="1",price="100",fee="0",execution_ns=BASE+2)]),
              broker,"independent-paper-broker-export")
        rec=reconcile_broker(intents,paper,broker.public_key(),expected_account="paper",
            expected_campaign=bundle["receipt"],now_ns=BASE+4,max_age_ns=GRID)
        review=envelope(dict(receipt=bundle["receipt"],candidate=digest(chosen.__dict__),observed_ns=BASE+3,paper_reconciliation=rec["receipt"],
                 prospective_verified=True,paper_reconciled=True,disposition="RESEARCH_MORE",execution_authority=False),
                 reviewer,"independent-research-review")
        result=qualify(bundle=bundle,completion=completion,authority_key=self.signer.public_key(),broker_export=paper,
            broker_key=broker.public_key(),intents=intents,account="paper",review=review,review_key=reviewer.public_key(),
            candidate=chosen,registry=LearningLedger(self.root/"learning.db"),proposal_key=proposal,
            now_ns=BASE+4,max_age_ns=GRID)
        self.assertEqual(result["promotion"],"BLOCKED")
        self.assertEqual(result["signed_rsi_packet"]["role"],"scorpion-institutional-research-proposal")
        # The full institutional CI includes the exact RSI intake commit.
        try:
            from institutional_intake import admit
        except ImportError:
            admit=None
        if admit:
            from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat
            public=self.root/"proposal.pub"
            public.write_bytes(proposal.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw))
            receipt=admit(self.root/"rsi.sqlite",result["signed_rsi_packet"],public)
            self.assertGreater(receipt["queued"],0)
            self.assertFalse(receipt["execution_authority"])
        with self.assertRaises(Exception):
            execute(self.root,f.plan(),KEY,now_ns=END,native_delay_ns=1,authority=client)

    def test_familywise_diagnostics(self):
        matrix={"edge":[2+(i%7)*0.2 for i in range(120)],"null":[(-1)**i for i in range(120)]}
        a=familywise_training(matrix,block_size=3,draws=199,seed=4)
        self.assertEqual(a,familywise_training(matrix,block_size=3,draws=199,seed=4))
        self.assertLessEqual(a["adjusted_p_values"]["edge"],.05)
        self.assertGreater(a["adjusted_p_values"]["null"],.05)
        self.assertIsNone(familywise_training({"a":[None]*120})["adjusted_p_values"])
        self.assertIsNone(familywise_training({"a":[1,2]})["adjusted_p_values"])

    def test_half_life_signatures_and_uncertainty(self):
        day=86_400_000_000_000
        windows=[envelope(dict(start_ns=BASE+i*day,end_ns=BASE+(i+1)*day,
                   mean_excess_usd=10*math.exp(-math.log(2)*i/4),observations=100,
                   receipt=f"{i:064x}",prospective_verified=True),self.signer,"prospective-alpha-window") for i in range(10)]
        result=verified_alpha_half_life(windows,self.signer.public_key())
        self.assertAlmostEqual(result["half_life_days"],4,places=6)
        with self.assertRaises(PermissionError):
            verified_alpha_half_life(windows,self.worker.public_key())
        self.assertIsNone(verified_alpha_half_life(windows[:3],self.signer.public_key())["half_life_days"])

    def test_iv_and_margin_evidence(self):
        mark=european(100,100,.5,.25,.02,0,"CALL")["value"]
        self.assertAlmostEqual(implied_vol(mark,100,100,.5,.02,0,"CALL"),.25,places=8)
        quotes=[dict(instrument="OPTION",underlying="A",spot=100,strike=100,years=.5,rate=.02,dividend=0,
                    right="CALL",bid=mark-.1,ask=mark+.1,event_ns=BASE,available_ns=BASE+1,evidence="a"*64)]
        surface=fit_quotes(quotes,as_of_ns=BASE+2,max_age_ns=GRID)
        self.assertAlmostEqual(surface["observations"][0]["iv_mid"],.25,places=8)
        risk=stress_portfolio([Position("OPTION","A","CALL",1,100,100,100,.5,.25)],
                              [Scenario("down",{"A":-.1},.1,1)])
        signed=envelope(dict(account="paper",portfolio=risk["portfolio"],mode="PAPER",observed_ns=BASE,
                    initial_usd=1000,maintenance_usd=900,source_receipt="a"*64),self.signer,"paper-margin-observation")
        result=margin_comparison(risk,signed,self.signer.public_key(),expected_account="paper",now_ns=BASE+1,max_age_ns=GRID)
        self.assertEqual(result["broker_observed_initial_usd"],1000)
        self.assertFalse(result["exchange_margin_formula_verified"])

    def test_broker_reconciliation_and_tamper(self):
        campaign="c"*64
        intentions=[dict(client_id="id",symbol="A",side="BUY",quantity="2",submitted_ns=BASE,benchmark_price="10")]
        p=dict(account="paper",campaign=campaign,mode="PAPER",observed_ns=BASE+3,source_receipt="b"*64,
               coverage_complete=True,intent_root=digest(intentions),orders=[dict(client_id="id",broker_id="broker",symbol="A",side="BUY",
                   quantity="2",filled_quantity="2",status="FILLED")],
               fills=[dict(fill_id="f1",broker_id="broker",symbol="A",side="BUY",quantity="1",price="10.1",fee=".01",execution_ns=BASE+1),
                      dict(fill_id="f2",broker_id="broker",symbol="A",side="BUY",quantity="1",price="10.2",fee=".01",execution_ns=BASE+2)])
        def run():
            return reconcile_broker(intentions,envelope(p,self.signer,"independent-paper-broker-export"),self.signer.public_key(),
                               expected_account="paper",expected_campaign=campaign,now_ns=BASE+4,max_age_ns=GRID)
        result=run()
        self.assertEqual(result["reconciled_orders"][0]["cost_vs_benchmark"],"0.32")
        p["fills"].pop()
        with self.assertRaises(ValueError): run()

    def test_compounding_consumes_evidence_once(self):
        c=Candidate("alpha",3,5,"momentum")
        review=envelope(dict(receipt="c"*64,candidate=digest(c.__dict__),observed_ns=BASE,paper_reconciliation="b"*64,
                          prospective_verified=True,paper_reconciled=True,disposition="RESEARCH_MORE",
                          execution_authority=False),self.signer,"independent-research-review")
        ledger=LearningLedger(self.root/"learning.db")
        result=ledger.propose(review,self.signer.public_key(),c,now_ns=BASE+1,max_age_ns=GRID)
        self.assertEqual(len(result["children"]),3)
        self.assertTrue(result["fresh_holdout_required"])
        self.assertEqual(ledger.audit()["records"],1)
        with self.assertRaises(PermissionError): ledger.propose(review,self.signer.public_key(),c,now_ns=BASE+1,max_age_ns=GRID)

    def test_matched_storage_backends(self):
        result=benchmark(rows=1000,repeats=2,arctic_nonproduction=True)
        self.assertEqual(set(result["backends"]),{"arcticdb","parquet","duckdb"})
        self.assertTrue(all(v["rows_verified"]==500 for v in result["backends"].values()))
        self.assertFalse(result["production_throughput_verified"])

if __name__=="__main__": unittest.main()
