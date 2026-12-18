from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

from test_apex_wave5 import key, sign
from test_apex_wave6 import surveillance_fixture
from test_apex_wave11 import POLICIES, fixture

from scorpion.apex_challenger import Policy, evaluate, holm, sign_tail
from scorpion.apex_native import NS
from scorpion.apex_path_integrity import review
from scorpion.apex_research_agent import Task, run_task
from scorpion.apex_runner_native import Session
from scorpion.provenance import canonical_json, stable_hash


class ChallengerTests(unittest.TestCase):
    def test_exact_sign_and_family_correction(self):
        self.assertEqual(sign_tail(4, 0), Fraction(1, 16))
        self.assertEqual(sign_tail(2, 2), Fraction(11, 16))
        self.assertEqual(sign_tail(0, 0), Fraction(1))
        self.assertEqual(holm((Fraction(1, 100), Fraction(4, 100), Fraction(1))),
                         (Fraction(3, 100), Fraction(8, 100), Fraction(1)))
        with self.assertRaises(ValueError):
            holm((Fraction(-1),))

    def test_sealed_native_challenge_and_agent_dispatch(self):
        plan, segments, records, native, md, cap, admitted, runner = fixture()
        audited = review(plan, admitted, native, POLICIES, "MICRO", runner)
        policy = Policy((Session("first", 80*NS, 220*NS, ("call-1",)),
                         Session("second", 1080*NS, 1220*NS, ("second",))),
                        "base", ("split",), 10000, (1, 2), 2)
        cu, rs = key("CUSTODIAN", "cu"), key("RESEARCHER", "rs")
        family = stable_hash((stable_hash(plan), runner.policy_sha256, policy))
        seal = sign(cu, "apex-challenger-seal", 10, family)
        proof = sign(rs, "apex-challenger-review", 2200,
                     stable_hash((family, runner.report_sha256, audited.report_sha256)))
        result = evaluate(plan, runner, audited, policy, seal, cu[1], proof, rs[1])
        self.assertEqual(len(result.challenges), len(plan.delays_ms)*len(plan.stress_ticks)*2)
        self.assertTrue(all(c.raw_p is None for c in result.challenges if c.block_size == 2))
        self.assertTrue(all(c.bounds.count == 2 for c in result.delay_cells))
        self.assertTrue(all(c.underlying_bounds[0].count == 2 for c in result.delay_cells))
        self.assertFalse(result.authorizes_orders)
        self.assertFalse(result.establishes_null_assumptions)
        with self.assertRaises(ValueError):
            evaluate(plan, runner, audited, replace(policy, clip_cents=1), seal, cu[1],
                     proof, rs[1])
        payload = canonical_json(dict(authority="RESEARCH_ONLY", plan=plan,
                                      segments=segments, records=records, capture_claim=cap,
                                      native_policy=native, size="MICRO", policies=POLICIES,
                                      challenger=policy, seal=seal, review=proof)).encode()
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            path = root/"challenge.json"
            path.write_bytes(payload)
            path.chmod(0o600)
            t = Task("test", "challenger", path.name, hashlib.sha256(payload).hexdigest(),
                     (), 1, 1)
            keys = {k[1].key_id: k[1] for k in (cu, rs, md)}
            actual = json.loads(run_task(t, root, keys))
            self.assertEqual(actual["report_sha256"], result.report_sha256)


    def test_agent_surveillance_preserves_advisory_only_status(self):
        roster, policy, seal, cu, sessions, observer, now = surveillance_fixture()
        payload = canonical_json(dict(authority="RESEARCH_ONLY", roster=roster,
                                      policy=policy, seal=seal, sessions=sessions,
                                      observer_key_id=observer.key_id, now_ms=now)).encode()
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            path = root/"monitor.json"
            path.write_bytes(payload)
            path.chmod(0o600)
            t = Task("monitor", "monitor", path.name, hashlib.sha256(payload).hexdigest(),
                     (), 1, 1)
            result = json.loads(run_task(t, root, {cu.key_id: cu, observer.key_id: observer}))
            self.assertEqual(result["disposition"], "SUSPENSION_REVIEW_REQUESTED")
            self.assertFalse(result["authorizes_venue_suspension"])
            self.assertFalse(result["conditional_assumptions_verified"])
