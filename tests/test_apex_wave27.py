from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import test_apex_wave21 as wave21
from test_apex_wave5 import HEX, key, sign

from scorpion.apex_campaign_dossier import Dossier
from scorpion.apex_entry_verdict import Qualification
from scorpion.apex_opportunity_admission import Policy, assess
from scorpion.apex_opportunity_tournament import (
    Alternative,
    Burden,
    Estimate,
    Forecast,
    Protocol,
    Window,
    _portfolios,
    _risk,
    evaluate,
)
from scorpion.apex_portfolio_guard import Shock
from scorpion.apex_research_agent import Task, run_task
from scorpion.apex_wave27_cli import execute
from scorpion.provenance import canonical_json, stable_hash


class OpportunityTests(unittest.TestCase):
    def setUp(self):
        fixture = wave21.NativeDecisionTests()
        fixture.setUp()
        self.f = fixture
        self.c = fixture.c
        self.cu, self.md, self.forecaster = fixture.cu, fixture.md, fixture.rs
        self.qu = key("RESEARCHER", "qualifier")
        self.ar = key("ACCOUNT_REVIEWER", "burden")
        self.keys = {x[1].key_id: x[1] for x in
                     (self.cu, self.md, self.forecaster, self.qu, self.ar)}
        self.p = Protocol(
            stable_hash(self.c), self.forecaster[1].key_id, self.ar[1].key_id,
            self.qu[1].key_id, self.md[1].key_id,
            (Window("w", 120, tuple(sorted(i.identity for i in self.c.intents))),),
            fixture.model.native, (0, 1), 20, (0, 1), (0, 20),
            (Shock("dd", -10, -10), Shock("uu", 10, 10),
             Shock("du", -10, 10), Shock("ud", 10, -10)),
            1, 10000, 10, 100, 10000, 20, 600)
        self.q = Qualification(self.c.strategy_sha256, self.c.seal_sha256, HEX, 200,
                               "PAPER_REVIEW_QUALIFIED")
        self.b = Burden("w", 0, (0, 0, 0, 0))
        self.forecast = Forecast("w", tuple(
            Estimate(Alternative(i, d), 10000 if i == "i" and d == 0 else 2000)
            for i in self.p.windows[0].intents for d in self.p.delays_ms))

    def capture(self, thin=False):
        cap = self.f.make_capture(thin=thin)
        return replace(cap, claim=sign(self.md, "apex-native-capture-review", 510,
                                       cap.claim.payload_sha256))

    def evidence(self, p, forecast, burden, qualification):
        seal = sign(self.cu, "apex-opportunity-protocol", 99, stable_hash(p))
        qc = sign(self.qu, "apex-entry-qualification", 98, stable_hash(qualification))
        f = () if forecast is None else ((forecast, sign(
            self.forecaster, "apex-opportunity-forecast", 119, stable_hash((stable_hash(p),
                                                                           forecast)))),)
        b = () if burden is None else ((burden, sign(
            self.ar, "apex-opportunity-burden", 119, stable_hash((stable_hash(p), burden)))),)
        return seal, qc, f, b

    def run_report(self, p=None, forecast=True, burden=True, qualification=None, thin=False):
        p = p or self.p
        q = qualification or self.q
        f = self.forecast if forecast is True else forecast
        b = self.b if burden is True else burden
        seal, qc, fs, bs = self.evidence(p, f, b, q)
        return evaluate(self.c, p, seal, q, qc, fs, bs, self.capture(thin), self.keys, 600)

    def test_selected_estimate_independent_of_capture_and_cost_decomposition(self):
        r = self.run_report()
        w = r.windows[0]
        self.assertEqual(w.chosen, (Alternative("i", 0),))
        self.assertEqual(w.declared_robust_score_cents, 8800)
        self.assertEqual(w.feasible_portfolios, 7)
        self.assertEqual(len(w.cells), 24)
        self.assertEqual(w.worst_joint_stress_cents, 5500)
        self.assertFalse(r.authorizes_orders)
        normal = next(c for c in w.cells if c.alternative == w.chosen[0]
                      and c.stress_ticks == 1 and c.extra_fee_cents == 20)
        self.assertEqual(normal.net_cents, 7300)
        self.assertEqual(normal.midpoint_net_twice_cents-2*normal.net_cents,
                         normal.friction_twice_cents)
        thin = self.run_report(thin=True).windows[0]
        self.assertEqual(thin.chosen, w.chosen)
        self.assertTrue(all(c.net_cents is None for c in thin.cells))
        self.assertTrue(all(s.regret_lower == 0 and s.regret_upper == 20000
                            for s in thin.scenarios))

    def test_fail_closed_and_abstention(self):
        for report, blocker in (
            (self.run_report(forecast=None), "INCOMPLETE_FORECAST_ROSTER"),
            (self.run_report(burden=None), "MISSING_BURDEN"),
            (self.run_report(qualification=replace(self.q, expires_ms=121)),
             "QUALIFICATION_BLOCKED_OR_EXPIRED"),
            (self.run_report(burden=replace(self.b, gross_micro=11)),
             "BASELINE_RISK_EXCEEDS_LIMIT"),
        ):
            w = report.windows[0]
            self.assertEqual(w.chosen, ())
            self.assertIn(blocker, w.blockers)
        self.assertEqual(self.run_report(burden=None).windows[0].scenarios, ())
        w = self.run_report(burden=replace(self.b, gross_micro=10)).windows[0]
        self.assertEqual(w.feasible_portfolios, 1)
        self.assertEqual(w.chosen, ())
        self.assertTrue(all(s.regret_upper == 0 for s in w.scenarios))
        w = self.run_report(p=replace(self.p, hurdle_cents=8800)).windows[0]
        self.assertEqual(w.chosen, ())
        self.assertEqual(w.choice_state, "ABSTAINED_BELOW_HURDLE_OR_RISK_LIMIT")

    def test_joint_shocks_prevent_false_diversification(self):
        i = self.c.intents[0]
        j = replace(i, identity="j", signal="js", root="MES", symbol="MESH2027",
                    quantity=4)
        w = Window("w", 120, ("i", "j"))
        p = replace(self.p, windows=(w,), max_gross_micro=20, max_stress_cents=6500)
        intents = {"i": i, "j": j}
        a, b = Alternative("i", 0), Alternative("j", 0)
        self.assertEqual(_risk((a, b), intents, self.b, p), (14, 11000))
        plans = _portfolios(w, p, intents, self.b)
        self.assertIn((a,), plans)
        self.assertIn((b,), plans)
        self.assertNotIn((a, b), plans)

    def test_signature_roster_and_cli(self):
        seal, qc, fs, bs = self.evidence(self.p, self.forecast, self.b, self.q)
        data = dict(campaign=self.c, protocol=self.p, seal=seal, qualification=self.q,
                    qualification_claim=qc, forecasts=[dict(forecast=f, claim=x) for f, x in fs],
                    burdens=[dict(burden=b, claim=x) for b, x in bs], capture=self.capture())
        self.assertEqual(execute(json.loads(canonical_json(data)), self.keys, 600),
                         self.run_report())
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root/"tournament.json"
            raw = canonical_json(dict(data, authority="RESEARCH_ONLY", as_of_ms=600)).encode()
            source.write_bytes(raw)
            source.chmod(0o600)
            task = Task("t", "opportunity-tournament", source.name,
                        hashlib.sha256(raw).hexdigest(), (), 1, 1)
            self.assertEqual(run_task(task, root, self.keys), canonical_json(self.run_report()))
        late = sign(self.forecaster, "apex-opportunity-forecast", 120,
                    stable_hash((stable_hash(self.p), self.forecast)))
        with self.assertRaises(ValueError):
            evaluate(self.c, self.p, seal, self.q, qc, ((self.forecast, late),), bs,
                     self.capture(), self.keys, 600)
        with self.assertRaises(ValueError):
            evaluate(self.c, self.p, seal, self.q, qc, fs+fs, bs,
                     self.capture(), self.keys, 600)
        with self.assertRaises(ValueError):
            self.run_report(p=replace(self.p, windows=(Window("w", 120, ("i",)),)))



    def test_independent_admission_retains_live_blockers(self):
        prior = replace(self.c, identity="prior", starts_ms=10, expires_ms=90,
                        intents=(replace(self.c.intents[0], created_ms=20, expires_ms=80),))
        values = (stable_hash(prior), HEX, HEX, HEX, 92, 1, 80, 100, ())
        paper = Dossier(*values, stable_hash(("apex-campaign-dossier-v1", values)))
        report = self.run_report()
        policy = Policy(2, 1, 100, 100000, 1, 1000, 100)
        cu = key("CUSTODIAN", "admission-cu")
        rs = key("RESEARCHER", "admission-rs")
        ar = key("ACCOUNT_REVIEWER", "admission-ar")
        keys = dict(self.keys, **{x[1].key_id: x[1] for x in (cu, rs, ar)})
        pin = stable_hash((stable_hash(self.c), stable_hash(self.p), stable_hash(prior), policy))
        seal = sign(cu, "apex-opportunity-admission-policy", 95, pin)
        paper_review = sign(ar, "apex-opportunity-admission-paper", 96,
                            stable_hash((pin, paper.report_sha256)))
        research_review = sign(rs, "apex-opportunity-admission-research", 600,
                               stable_hash((pin, report.report_sha256)))
        admission = assess(self.c, self.p, report, prior, paper, policy, seal,
                           research_review, paper_review, keys, 600)
        self.assertIn("INSUFFICIENT_DECISION_WINDOWS", admission.blockers)
        self.assertFalse(admission.authorizes_live_activation)
        self.assertEqual(len(admission.independent_live_requirements), 5)
        with self.assertRaises(ValueError):
            assess(self.c, self.p, report, prior, replace(paper, sampled_drawdown_cents=0),
                   policy, seal, research_review, paper_review, keys, 600)
        reused = sign(self.forecaster, "apex-opportunity-admission-research", 600,
                      stable_hash((pin, report.report_sha256)))
        with self.assertRaises(ValueError):
            assess(self.c, self.p, report, prior, paper, policy, seal, reused,
                   paper_review, keys, 600)


if __name__ == "__main__":
    unittest.main()
