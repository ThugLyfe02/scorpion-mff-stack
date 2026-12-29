from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from test_apex_wave5 import key, sign
from test_apex_wave6 import rebind_segments
from test_apex_wave11 import POLICIES, fixture

from scorpion.apex_agent_memory import EvidenceCampaign, SignedAnchor, snapshot
from scorpion.apex_native import NS, admit_native
from scorpion.apex_path_integrity import review
from scorpion.apex_regime_transition import Policy, evaluate, feature, transitions
from scorpion.apex_research_agent import Campaign, Task, initialize, inspect, run_task, step
from scorpion.apex_research_resources import Policy as ResourcePolicy
from scorpion.apex_research_resources import profile
from scorpion.apex_runner_native import Session
from scorpion.provenance import canonical_json, stable_hash


class TransitionTests(unittest.TestCase):
    def test_actual_replay_and_pre_receipt_invariance(self):
        plan, segments, records, native, md, capture, admitted, runner = fixture()
        audited = review(plan, admitted, native, POLICIES, "MICRO", runner)
        policy = Policy((Session("first", 80*NS, 220*NS, ("call-1",)),
                         Session("second", 1080*NS, 1220*NS, ("second",))),
                        "base", ("split",), 10*NS, 2, 500, 500, 2000*NS, 10000, 1)
        cu, rs = key("CUSTODIAN", "cu"), key("RESEARCHER", "rs")
        family = stable_hash((stable_hash(plan), runner.policy_sha256, native, policy))
        seal = sign(cu, "apex-transition-seal", 10, family)
        proof = sign(rs, "apex-transition-review", 2200,
                     stable_hash((family, admitted.report_sha256, runner.report_sha256,
                                  audited.report_sha256)))
        result = evaluate(plan, admitted, native, runner, audited, policy,
                          seal, cu[1], proof, rs[1])
        self.assertEqual(result.features[0].regime, "FLAT_NARROW")
        self.assertEqual(result.features[0].sampled, 3)
        self.assertEqual(result.transitions[1].state, "FLAT_NARROW->FLAT_NARROW")
        self.assertEqual(sum(c.count for c in result.cells),
                         len(plan.signals)*len(plan.delays_ms)*len(plan.stress_ticks))
        self.assertFalse(result.authorizes_orders)
        changed = tuple(replace(r, bid_nano=r.bid_nano+250_000_000,
                                ask_nano=r.ask_nano+250_000_000)
                        if r.recv_ns >= plan.signals[0].received_ms*NS else r for r in records)
        segs = rebind_segments(segments, changed)
        cp = sign(md, "apex-native-capture-review", 2000,
                  stable_hash((plan.contracts, segs, stable_hash(changed))))
        other = admit_native(plan.contracts, segs, changed, cp, md[1])
        self.assertEqual(feature(plan, other, native, policy, plan.signals[0]),
                         result.features[0])
        self.assertEqual(feature(plan, admitted, replace(native, max_quote_age_ns=NS),
                                 policy, plan.signals[0]).regime, "UNKNOWN")
        with self.assertRaises(ValueError):
            evaluate(plan, admitted, native, runner, audited, replace(policy, range_ppm=1),
                     seal, cu[1], proof, rs[1])
        payload = canonical_json(dict(authority="RESEARCH_ONLY", plan=plan, segments=segments,
                                      records=records, capture_claim=capture, native_policy=native,
                                      size="MICRO", policies=POLICIES, transition=policy,
                                      seal=seal, review=proof)).encode()
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            path = root/"transitions.json"
            path.write_bytes(payload)
            path.chmod(0o600)
            t = Task("t", "transitions", path.name, hashlib.sha256(payload).hexdigest(), (), 1, 1)
            actual = json.loads(run_task(t, root, {k[1].key_id: k[1] for k in (cu, rs, md)}))
            self.assertEqual(actual["report_sha256"], result.report_sha256)

    def test_ties_rolls_and_stale_transitions_are_not_joined(self):
        plan, _, _, native, _, _, admitted, _ = fixture()
        p = Policy((Session("a", 80*NS, 220*NS, ("call-1",)),
                    Session("b", 1080*NS, 1220*NS, ("second",))),
                   "base", ("split",), 10*NS, 2, 500, 500, 2000*NS, 10000, 1)
        a, b = (feature(plan, admitted, native, p, s) for s in plan.signals)
        self.assertEqual(transitions((a, b), 5*NS)[1].state, "OBSERVATION_GAP")
        self.assertEqual(transitions((a, replace(b, symbol="NQM2027")), 2000*NS)[1].state,
                         "CONTRACT_ROLL")
        tie = replace(a, signal="tie")
        rows = transitions((a, b, tie), 2000*NS)
        self.assertEqual([r.state for r in rows],
                         ["AMBIGUOUS_RECEIPT_TIE", "AMBIGUOUS_RECEIPT_TIE", "PRIOR_RECEIPT_TIE"])
        self.assertIsNone(rows[0].previous_signal)
        self.assertIsNone(rows[1].previous_signal)


    def test_anchored_duration_profiles_do_not_control_dispatch(self):
        plan, segments, records, native, md, capture, _, _ = fixture()
        cu, rs, obs = (key("CUSTODIAN", "cu"), key("RESEARCHER", "rs"),
                       key("SOURCE_OBSERVER", "obs"))
        keys = {x[1].key_id: x[1] for x in (cu, rs, obs, md)}
        trust = stable_hash(tuple(keys[k] for k in sorted(keys)))
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            tasks = []
            for qty in (1, 2, 3):
                raw = canonical_json(dict(authority="RESEARCH_ONLY", plan=plan,
                                          segments=segments, records=records,
                                          capture_claim=capture, native_policy=native,
                                          size="MICRO", quantity=qty)).encode()
                path = root/f"atlas-{qty}.json"
                path.write_bytes(raw)
                path.chmod(0o600)
                tasks.append(Task(f"t{qty}", "atlas", path.name, hashlib.sha256(raw).hexdigest(),
                                  (), qty*10, 1))
            c = Campaign("past", tuple(tasks[:2]), 2, 2, 4000, trust)
            seal = sign(cu, "apex-research-agent-seal", 2001, stable_hash(c))
            journal = root/"past.sqlite"
            initialize(journal, c, seal, cu[1], rs[1], keys)
            step(journal, c, seal, cu[1], rs[1], keys, root, 2100, lambda: 2110)
            q = step(journal, c, seal, cu[1], rs[1], keys, root, 2120, lambda: 2150)
            a = snapshot(c, seal, cu[1], rs[1], obs[1], keys, q, (), 2151)
            claim = sign(obs, "apex-agent-checkpoint", 2152, stable_hash(a))
            history = (EvidenceCampaign(c, seal, cu[1], rs[1], obs[1], (SignedAnchor(a, claim),)),)
            current = Campaign("current", (tasks[2],), 1, 1, 4000, trust)
            current_seal = sign(cu, "apex-research-agent-seal", 2153, stable_hash(current))
            current_path = root/"current.sqlite"
            initialize(current_path, current, current_seal, cu[1], rs[1], keys)
            queue = inspect(current_path, current, current_seal, cu[1], rs[1], keys, 2160)
            r = profile(current, queue, history, keys, ResourcePolicy(2, 9000), 2160)
            self.assertEqual(r.profiles[0].distinct_timed_inputs, 2)
            self.assertEqual(r.profiles[0].observed_upper_quantile_ms, 30)
            self.assertEqual(r.candidates[0].declared_uncertainty_per_ms.numerator, 1)
            self.assertEqual(r.candidates[0].rank, 1)
            self.assertFalse(r.changes_scheduling_policy)
            abstain = profile(current, queue, history, keys, ResourcePolicy(3, 9000), 2160)
            self.assertIsNone(abstain.candidates[0].rank)
            self.assertFalse(r.establishes_actual_compute_cost)
