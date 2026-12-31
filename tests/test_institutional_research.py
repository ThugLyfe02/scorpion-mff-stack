import csv
import hashlib
import io
import json
import sqlite3
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path

from institutional.evidence import digest
from institutional.research.admission import read_capture
from institutional.research.campaign import execute
from institutional.research.contracts import HEADER, SCHEMA, sign, Grant
from institutional.research.dependencies import correlation, dependency_graph
from institutional.research.examiner import examine
from institutional.research.registry import Registry, public_health
from institutional.research.replay import Replay, simulate_fill
from institutional.research.risk import european, Position, Scenario, stress_portfolio, scenario_matrix
from institutional.research.tournament import Candidate, Protocol, score, tournament, opportunities, decay_observatory, generate_candidates

BASE = 1_770_000_000_000_000_000
GRID = 1_000_000
END = BASE+60*GRID
KEY = b"synthetic-qualification-key-not-secret-123"
STREAM = (1, 101)
STREAM_B = (1, 102)


class Fixture:
    def __init__(self, root):
        self.root = root
        self.raw = root/"raw.dbn.fixture"
        self.raw.write_bytes(b"synthetic-not-native-dbn")
        self.definitions = root/"definitions.json"
        self.definitions.write_text(json.dumps([
            dict(publisher_id=1,instrument_id=i,symbol=s,start_ns=BASE-1,end_ns=END)
            for i,s in [(101,"SYNTH_A"),(102,"SYNTH_B")]]))
        self.rows = []
        for i in range(60):
            for inst, sym, multiplier in [(101,"SYNTH_A",1),(102,"SYNTH_B",2)]:
                t = BASE+i*GRID
                mid = int((100+i*multiplier)*1e9)
                self.rows.append(dict(ordinal=len(self.rows)+1,publisher_id=1,instrument_id=inst,
                    symbol=sym,event_ns=t,venue_recv_ns=t+1,available_ns=t+2,sequence=i,
                    flags=0,kind="QUOTE",bid_nano=mid-1_000_000,ask_nano=mid+1_000_000,
                    bid_size=20,ask_size=20,replaces_ordinal=""))
        self.grant = dict(grant_id="synthetic-grant",dataset="SYNTHETIC",schema=SCHEMA,
                          instruments=[101,102],start_ns=BASE,end_ns=END,expires_ns=END+GRID,
                          max_rows=1000,usage="synthetic-research",issuer="test-operator")
        self.normalized = root/"quote.csv"
        self.protocol = Protocol(BASE,BASE+30*GRID,END,GRID,2*GRID,2,0.001,10,2)
        self.candidates = (Candidate("momentum-one",1,0,"momentum"),Candidate("reversion-one",1,0,"reversion"))
        self.write()

    def write(self):
        with self.normalized.open("w",newline="") as f:
            writer=csv.DictWriter(f,fieldnames=HEADER)
            writer.writeheader()
            writer.writerows(self.rows)
        h=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
        self.capture = dict(capture_id="synthetic-capture",dataset="SYNTHETIC",schema=SCHEMA,grant_id=self.grant["grant_id"],
                            normalizer="fixture-v1",normalized_sha256=h(self.normalized),raw_sha256=h(self.raw),
                            definitions_sha256=h(self.definitions),row_count=len(self.rows),start_ns=BASE,end_ns=END,
                            clock_mode="independently-recorded-availability")
        self.grant_envelope={"grant": self.grant,"mac":sign(self.grant,KEY)}
        self.capture_envelope={"capture":self.capture,"mac":sign(self.capture,KEY)}
        (self.root/"grant.json").write_text(json.dumps(self.grant_envelope))
        (self.root/"capture.json").write_text(json.dumps(self.capture_envelope))

    def admit(self):
        return read_capture(normalized=self.normalized,raw=self.raw,definitions=self.definitions,
            grant_envelope=self.grant_envelope,capture_envelope=self.capture_envelope,key=KEY,now_ns=END)

    def plan(self):
        position=Position("SYNTH_OPT","SYNTH_A","CALL",1,100,100,100,0.1,0.25)
        scenario=Scenario("stress",{"SYNTH_A":-0.15},0.1,1)
        return dict(grant="grant.json",capture="capture.json",normalized="quote.csv",
                    raw="raw.dbn.fixture",definitions="definitions.json",protocol=asdict(self.protocol),
                    candidates=[asdict(c) for c in self.candidates],stream=list(STREAM),
                    dependency_streams=[list(STREAM),list(STREAM_B)],positions=[asdict(position)],scenarios=[asdict(scenario)])


class ResearchTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.f=Fixture(self.root)

    def test_admission_integrity_and_clock(self):
        rows,receipt=self.f.admit()
        self.assertEqual(len(rows),120)
        self.assertEqual(receipt["row_root"],digest([r.proof for r in rows]))
        self.assertFalse(receipt["raw_decode_equivalence_verified"])
        self.assertFalse(receipt["execution_authority"])

    def test_expired_and_bad_mac(self):
        with self.assertRaises(PermissionError):
            Grant.verify(self.f.grant_envelope,KEY,END+GRID)
        with self.assertRaises(PermissionError):
            Grant.verify(self.f.grant_envelope,b"x"*32,END)

    def test_hash_mutation(self):
        self.f.raw.write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError,"bytes"):
            self.f.admit()

    def test_outside_instrument_scope(self):
        self.f.grant["instruments"]=[101]
        self.f.write()
        with self.assertRaises(PermissionError):
            self.f.admit()

    def test_gap_in_export_ordinals(self):
        self.f.rows[6]["ordinal"]=20
        self.f.write()
        with self.assertRaisesRegex(ValueError,"ordinal"):
            self.f.admit()

    def test_clock_regression(self):
        self.f.rows[5]["available_ns"]=BASE
        self.f.write()
        with self.assertRaises(ValueError):
            self.f.admit()

    def test_definition_mismatch(self):
        self.f.rows[0]["symbol"]="WRONG"
        self.f.write()
        with self.assertRaisesRegex(ValueError,"identity"):
            self.f.admit()

    def test_future_quote_not_visible_and_stale(self):
        rows,_=self.f.admit()
        r=Replay(rows)
        r.advance(BASE)
        self.assertIsNone(r.quote(STREAM,max_age_ns=GRID).quote)
        r.advance(BASE+2)
        self.assertEqual(r.quote(STREAM,max_age_ns=GRID).quote.ordinal,1)
        r.advance(BASE+GRID)
        self.assertIsNone(r.quote(STREAM,max_age_ns=GRID-1).quote)
        with self.assertRaises(ValueError):
            r.advance(BASE)

    def test_correction_is_not_backdated(self):
        first=self.f.rows[0]
        second=self.f.rows[2]
        second.update(event_ns=first["event_ns"],kind="CORRECTION",replaces_ordinal=1,bid_nano=110_000_000_000,
                      ask_nano=111_000_000_000)
        self.f.write()
        rows,_=self.f.admit()
        r=Replay(rows)
        r.advance(BASE+2)
        self.assertEqual(r.quote(STREAM,max_age_ns=3*GRID).quote.ordinal,1)
        r.advance(BASE+GRID+2)
        self.assertEqual(r.quote(STREAM,max_age_ns=3*GRID).quote.ordinal,3)

    def test_correction_rejects_wrong_target(self):
        self.f.rows[2].update(kind="CORRECTION",replaces_ordinal=2)
        self.f.write()
        with self.assertRaisesRegex(ValueError,"lineage"):
            self.f.admit()

    def test_gap_latches_and_withdrawal(self):
        for kind in ("GAP","WITHDRAW"):
            with self.subTest(kind=kind):
                self.f.rows[2].update(kind=kind,bid_nano="",ask_nano="",bid_size="",ask_size="")
                self.f.write()
                rows,_=self.f.admit()
                r=Replay(rows)
                r.advance(BASE+GRID+2)
                self.assertIsNone(r.quote(STREAM,max_age_ns=3*GRID).quote)
                r.advance(BASE+2*GRID+2)
                self.assertEqual(r.quote(STREAM,max_age_ns=3*GRID).quote is None,kind=="GAP")

    def test_delay_and_capacity(self):
        rows,_=self.f.admit()
        r=Replay(rows)
        r.advance(BASE+2)
        self.assertIsNone(simulate_fill(r,STREAM,"BUY",1,BASE+2,GRID))
        self.assertIsNone(simulate_fill(r,STREAM,"BUY",100,BASE,GRID))
        self.assertEqual(simulate_fill(r,STREAM,"BUY",1,BASE,GRID).price_nano,self.f.rows[0]["ask_nano"])

    def test_option_put_call_parity_and_finite_difference(self):
        c=european(100,100,1,.2,.01,0,"CALL")
        p=european(100,100,1,.2,.01,0,"PUT")
        import math
        self.assertAlmostEqual(c["value"]-p["value"],100-100*math.exp(-.01))
        delta=(european(100.001,100,1,.2,.01,0,"CALL")["value"]-
               european(99.999,100,1,.2,.01,0,"CALL")["value"])/.002
        self.assertAlmostEqual(c["delta"],delta,places=7)
        self.assertEqual(european(120,100,0,.2,0,0,"CALL")["value"],20)
        self.assertIsNone(european(120,100,0,.2,0,0,"CALL")["gamma"])

    def test_risk_twin_and_no_margin_claim(self):
        positions=[Position("OPT","A","CALL",-2,100,100,100,0.1,.2),
                   Position("STOCK","A","STOCK",100,1,100)]
        risk=stress_portfolio(positions,[Scenario("up",{"A":0.2},.1,1),Scenario("down",{"A":-.2},.1,1)])
        self.assertEqual(len(risk["scenarios"]),2)
        self.assertFalse(risk["broker_margin_verified"])
        self.assertFalse(risk["execution_authority"])
        grid=scenario_matrix(["A"])
        self.assertEqual(len(grid),56)
        self.assertEqual(len(stress_portfolio(positions,grid)["scenarios"]),56)
        with self.assertRaises(ValueError):
            stress_portfolio(positions,[Scenario("bad",{},.1,1)])

    def test_dependency_alignment(self):
        rows,_=self.f.admit()
        cutoffs=[BASE+i*GRID+2 for i in range(20)]
        report=dependency_graph(rows,(STREAM,STREAM_B),cutoffs,max_age_ns=GRID)
        edge=report["edges"][0]
        self.assertEqual(edge["paired_observations"],19)
        self.assertGreater(edge["pearson_log_return"],0.9)
        self.assertFalse(edge["causal_claim"])
        self.assertIsNone(correlation([1,1,1],[2,3,4]))

    def test_tournament_selection_and_stress(self):
        rows,_=self.f.admit()
        report,outcomes=tournament(rows,STREAM,self.f.candidates,self.f.protocol)
        self.assertEqual(report["selected"],"momentum-one")
        hold=report["holdout"]
        self.assertEqual(hold["qualification"],"NOT_QUALIFIED_RESEARCH_ONLY")
        self.assertGreater(hold["normal"]["net_usd"],hold["triple_fee_stress"]["net_usd"])
        self.assertEqual(hold["normal"]["cases"],hold["fixed_latency_counterfactual"]["cases"])
        self.assertEqual(hold["normal"]["cases"],hold["fixed_later_exit_counterfactual"]["cases"])
        self.assertTrue(all(row["decision_ns"]>=self.f.protocol.split_ns for row in outcomes))
        self.assertFalse(report["execution_authority"])
        self.assertGreater(len(decay_observatory(outcomes,block=3)["blocks"]),0)

    def test_incomplete_exit_not_treated_as_zero(self):
        c=Candidate("always",1,0,"always_long")
        report,outcomes=score(c,[(BASE,(100.,),{})],self.f.protocol,1)
        self.assertEqual(report["unresolved"],1)
        self.assertIsNone(report["net_usd"])
        self.assertIsNone(outcomes[0]["pnl"])

    def test_falsification(self):
        rows,_=self.f.admit()
        report=examine(rows,STREAM,self.f.candidates[0],self.f.protocol)
        self.assertTrue(report["passed"])
        self.assertTrue(all(report["checks"].values()))

    def test_one_use_enrollment_across_capture_identity(self):
        _,admission=self.f.admit()
        registry=Registry(self.root/"registry.db")
        first=registry.reserve(admission,STREAM,self.f.protocol,self.f.candidates)
        changed={**admission,"capture":"a"*64}
        changed["receipt"]=digest({k:v for k,v in changed.items() if k!="receipt"})
        with self.assertRaises(PermissionError):
            registry.reserve(changed,STREAM,self.f.protocol,self.f.candidates)
        # durable even if the original run did not complete
        with self.assertRaises(PermissionError):
            Registry(self.root/"registry.db").reserve(admission,STREAM,self.f.protocol,self.f.candidates)
        with sqlite3.connect(self.root/"registry.db") as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("DELETE FROM reservations")
        self.assertEqual(len(first),64)

    def test_full_campaign_and_redacted_health(self):
        health=execute(self.root,self.f.plan(),KEY,now_ns=END)
        self.assertEqual(health["component_count"],7)
        self.assertNotIn("SYNTH_A",json.dumps(health))
        self.assertFalse(health["execution_authority"])
        registry=Registry(self.root/"research-registry.sqlite")
        payload_files=list(self.root.glob("*.json"))
        bundle=next(json.loads(p.read_text()) for p in payload_files if len(p.stem)==64)
        self.assertEqual(registry.read(bundle["enrollment"]),bundle)
        self.assertEqual(health,public_health(bundle))
        with self.assertRaises(PermissionError):
            execute(self.root,self.f.plan(),KEY,now_ns=END)

    def test_real_gs_training_crosscheck(self):
        from institutional.sources import ROOT
        if not (ROOT/"vendor/gs-quant/.git").exists():
            self.skipTest("upstream source not hydrated")
        try:
            import pandas, scipy, statsmodels
        except ImportError:
            self.skipTest("qualification dependencies not installed")
        from institutional.research.gs_validation import verify_training
        rows,_=self.f.admit()
        report=verify_training(rows,STREAM,self.f.protocol)
        self.assertGreater(report["returns_verified"],0)
        self.assertFalse(report["execution_authority"])

    def test_large_candidate_registry(self):
        candidates=generate_candidates(range(1,26),range(40))
        self.assertEqual(len(candidates),2000)
        self.assertEqual(len({c.name for c in candidates}),2000)
        rows,_=self.f.admit()
        report,_=tournament(rows,STREAM,candidates,replace(self.f.protocol,max_trials=2000))
        self.assertEqual(report["trials"],2000)
        self.assertEqual(len(report["training_board"]),2000)


if __name__=="__main__":
    unittest.main()
