import json
import tempfile
import unittest
from pathlib import Path
from dataclasses import replace
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from institutional.evidence import digest
from institutional.research.frontier import counterfactual_atlas,interaction_observatory,market_panel,seal
from institutional.research.intelligence_memory import Memory,KINDS
from institutional.research.research_allocator import allocate,allocate_from_memory
from institutional.research.execution_calibration import calibrate
from institutional.research.immune import assess
from institutional.research.custody import envelope
from institutional.research.campaign import execute
from test_institutional_research import Fixture,BASE,GRID,END,KEY,STREAM,STREAM_B

class Frontier(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.fixture=Fixture(self.root)

    def test_causal_frontier_and_holdout_mutation(self):
        f=self.fixture;rows,_=f.admit();p=f.protocol
        def calc(r):
            return (counterfactual_atlas(r,STREAM,f.candidates[0],p),
                    interaction_observatory(r,STREAM,f.candidates,p),
                    market_panel(r,(STREAM,STREAM_B),range(p.start_ns,p.split_ns,p.grid_ns),max_age_ns=p.max_age_ns))
        original=calc(rows)
        edited=tuple(replace(r,bid_nano=r.bid_nano+100000000,ask_nano=r.ask_nano+100000000)
                     if r.event_ns>=p.split_ns else r for r in rows)
        self.assertEqual(original,calc(edited))
        self.assertGreater(original[0]["comparisons"]["triple_fee"]["matched"],0)
        self.assertEqual(original[1]["edges"][0]["pnl_correlation"],-1)
        self.assertEqual(len(original[2]["liquidity_edges"]),1)
        self.assertTrue(all(r["execution_authority"] is False for r in original))

    def test_gap_resets_regime(self):
        f=self.fixture;rows,_=f.admit();p=f.protocol
        r=rows[10];rows=(*rows[:10],replace(r,kind="GAP",bid_nano=None,ask_nano=None,bid_size=None,ask_size=None),*rows[11:])
        panel=market_panel(rows,(STREAM,STREAM_B),range(p.start_ns,p.split_ns,p.grid_ns),max_age_ns=p.max_age_ns,window=3)
        self.assertGreater(panel["streams"][0]["unavailable"],10)
        self.assertLess(panel["streams"][1]["unavailable"],panel["streams"][0]["unavailable"])

    def test_campaign_seals_frontier_and_immune(self):
        f=self.fixture;execute(self.root,f.plan(),KEY,now_ns=END)
        bundle=next(json.loads(p.read_text()) for p in self.root.glob("*.json") if len(p.stem)==64)
        report=bundle["components"]["frontier"]
        self.assertEqual(bundle["component_receipts"]["frontier"],report["receipt"])
        self.assertFalse(assess(bundle)["execution_authority"])
        bundle["components"]["frontier"]["atlas"]["partition"]="HOLDOUT"
        # Outer hash is not sufficient to hide component tampering.
        bundle["receipt"]=digest({k:v for k,v in bundle.items() if k!="receipt"})
        self.assertIn("COMPONENT_INTEGRITY:frontier",assess(bundle)["findings"])

    def test_memory_quarantine_causality_and_allocator(self):
        keys={k:Ed25519PrivateKey.generate() for k in KINDS}
        m=Memory(self.root/"memory.sqlite",{k:v.public_key() for k,v in keys.items()})
        report=seal({"promotion":"BLOCKED","kind":"campaign"})
        subject=report["receipt"]
        def add(kind,rep,when,previous=None):
            disposition={"campaign":"OBSERVED","paper-calibration":"OBSERVED","quarantine":"QUARANTINED","release":"RELEASED"}[kind]
            signed=envelope(dict(subject=subject,evidence=rep["receipt"],observed_ns=when,disposition=disposition,previous_quarantine=previous),
                            keys[kind],"memory-"+kind)
            return m.append(signed,rep,now_ns=when,max_age_ns=100)
        a=add("campaign",report,10)
        r=dict(id="study",conflict_group="scope",evidence=subject,cost_units=1,compute_units=1,utility_units=3,eligible=True)
        self.assertEqual(allocate_from_memory(m,[r],cutoff_ns=9,cost_budget=1,compute_budget=1)["selected"],[])
        self.assertEqual(allocate_from_memory(m,[r],cutoff_ns=10,cost_budget=1,compute_budget=1)["selected"],["study"])
        q=seal({"subject":subject,"reason":"bad data"})
        add("quarantine",q,20)
        self.assertEqual(m.snapshot(subject,20)["status"],"QUARANTINED")
        self.assertEqual(m.snapshot(subject,19)["status"],"OBSERVED")
        self.assertEqual(allocate_from_memory(m,[r],cutoff_ns=20,cost_budget=1,compute_budget=1)["selected"],[])
        release=seal({"subject":subject,"reason":"independently addressed"})
        with self.assertRaises(PermissionError):add("release",release,30,"a"*64)
        head=add("release",release,30,q["receipt"])
        self.assertEqual(m.snapshot(subject,30)["status"],"OBSERVED")
        self.assertEqual(m.audit(expected_root=head["root"])["records"],3)
        with self.assertRaises(RuntimeError):m.audit(expected_root=a["root"])

    def test_allocator_exact_conflict_and_budget(self):
        def r(i,c,t,u,g):
            return dict(id=f"s{i}",conflict_group=g,evidence=f"{i:064x}",cost_units=c,compute_units=t,utility_units=u,eligible=True)
        jobs=[r(1,4,4,9,"a"),r(2,2,2,6,"a"),r(3,2,2,6,"b"),r(4,0,1,4,"c")]
        result=allocate(jobs,cost_budget=4,compute_budget=5)
        self.assertEqual(result["selected"],["s2","s3","s4"])
        self.assertEqual(result["utility_units"],16)
        self.assertFalse(result["launch_authority"])

    def test_calibration_requires_signed_reconciled_fill(self):
        signer=Ed25519PrivateKey.generate();campaign="a"*64
        intents=[dict(client_id="i",symbol="SPY",side="BUY",quantity="2",submitted_ns=1,benchmark_price="100")]
        p=dict(account="paper",campaign=campaign,mode="PAPER",observed_ns=4,source_receipt="b"*64,
               intent_root=digest(intents),coverage_complete=True,
               orders=[dict(client_id="i",broker_id="o",symbol="SPY",side="BUY",quantity="2",filled_quantity="1",status="CANCELED")],
               fills=[dict(fill_id="f",broker_id="o",symbol="SPY",side="BUY",quantity="1",price="101",fee="0.1",execution_ns=2)])
        report=calibrate(intents,envelope(p,signer,"independent-paper-broker-export"),signer.public_key(),
                         account="paper",campaign=campaign,now_ns=5,max_age_ns=5)
        self.assertEqual(report["groups"][0]["filled_fraction"],"0.5")
        self.assertEqual(report["groups"][0]["median_cost_bps"],"110.000")
        self.assertIsNone(report["groups"][0]["empirical_p90_cost_bps"])
        p["orders"][0]["filled_quantity"]="2"
        with self.assertRaises(ValueError):calibrate(intents,envelope(p,signer,"independent-paper-broker-export"),signer.public_key(),
                         account="paper",campaign=campaign,now_ns=5,max_age_ns=5)

    def test_adaptive_history_quarantines_and_no_future(self):
        from institutional.research.execution_calibration import adaptive_history
        keys={k:Ed25519PrivateKey.generate() for k in KINDS}
        m=Memory(self.root/"adaptive.sqlite",{k:v.public_key() for k,v in keys.items()})
        def add(kind,subject,rep,when,disposition="OBSERVED"):
            signed=envelope(dict(subject=subject,evidence=rep["receipt"],observed_ns=when,disposition=disposition,previous_quarantine=None),
                            keys[kind],"memory-"+kind)
            m.append(signed,rep,now_ns=when,max_age_ns=100)
        for n in range(3):
            camp=seal({"promotion":"BLOCKED","fixture_index":n});s=camp["receipt"]
            add("campaign",s,camp,10+2*n)
            report=seal({"kind":"paper-calibration","campaign":s,"account_scope":digest("paper"),"reconciliation":f"{n:064x}",
                         "fills":10,"groups":[dict(symbol="SPY",side="BUY",filled_quantity="10",requested_quantity="20",
                                                   empirical_p90_cost_bps=str(n+1))]})
            add("paper-calibration",s,report,11+2*n)
        result=adaptive_history(m,account="paper",symbol="SPY",side="BUY",cutoff_ns=15)
        self.assertEqual(result["empirical_p90_upper_envelope"],"3")
        self.assertEqual(result["pooled_filled_fraction"],"0.5")
        self.assertIsNone(adaptive_history(m,account="paper",symbol="SPY",side="BUY",cutoff_ns=13)["empirical_p90_upper_envelope"])
        add("quarantine",s,seal({"subject":s,"reason":"contamination"}),16,"QUARANTINED")
        self.assertIsNone(adaptive_history(m,account="paper",symbol="SPY",side="BUY",cutoff_ns=16)["empirical_p90_upper_envelope"])
