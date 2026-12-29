from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import test_apex_wave22 as wave22
from test_apex_wave5 import HEX, key, sign

from scorpion.apex_agent_memory import GENESIS, Anchor, EvidenceCampaign, SignedAnchor
from scorpion.apex_dependency_intelligence import Challenge, Hypothesis, Protocol, analyze
from scorpion.apex_research_agent import Campaign, Outcome, Task, _binding, run_task
from scorpion.apex_wave26_cli import execute
from scorpion.provenance import canonical_json, stable_hash


class DependencyTests(unittest.TestCase):
    def setUp(self):
        self.cu = key("CUSTODIAN", "cu")
        self.r1, self.r2 = key("RESEARCHER", "r1"), key("RESEARCHER", "r2")
        self.o1, self.o2 = key("SOURCE_OBSERVER", "o1"), key("SOURCE_OBSERVER", "o2")
        self.critic = key("RESEARCHER", "critic")
        self.keys = {k[1].key_id: k[1] for k in
                     (self.cu, self.r1, self.r2, self.o1, self.o2, self.critic)}
        self.a = Task("a", "atlas", "a.json", "a"*64, (), 1, 1)
        self.b = Task("b", "fragility", "b.json", "b"*64, ("a",), 1, 1)
        self.aid = stable_hash((self.a.mode, self.a.input_sha256))
        self.bid = stable_hash((self.b.mode, self.b.input_sha256))
        self.bundles = (self.bundle("one", self.r1, self.o1),
                        self.bundle("two", self.r2, self.o2))
        self.protocol = self.make_protocol(self.bundles)

    def bundle(self, name, r, o, conflict=False, reverse=False, observed=30):
        a, b = self.a, self.b
        if reverse:
            a, b = replace(a, depends=("b",)), replace(b, depends=())
        trust = stable_hash(tuple(self.keys[k] for k in sorted(self.keys)))
        c = Campaign(name, (a, b), 2, 2, 100, trust)
        seal = sign(self.cu, "apex-research-agent-seal", 10, stable_hash(c))
        outcomes = tuple(Outcome(t.identity, "REVIEWED", t.input_sha256,
                                 "c"*64 if conflict and t.identity == "a" else HEX,
                                 1, 20, 25)
                         for t in c.tasks)
        a0 = Anchor(_binding(c, seal, self.cu[1], r[1], self.keys), 1, GENESIS, observed,
                    outcomes)
        proof = sign(o, "apex-agent-checkpoint", observed+1, stable_hash(a0))
        return EvidenceCampaign(c, seal, self.cu[1], r[1], o[1], (SignedAnchor(a0, proof),))

    def make_protocol(self, bundles):
        return Protocol(tuple(sorted(stable_hash(b.campaign) for b in bundles)),
                        (Hypothesis("base", (), (self.aid,), 2),
                         Hypothesis("dependent", ("base",), (self.bid,), 3)),
                        (self.critic[1].key_id,), 2, 2, 100)

    def run_report(self, bundles=None, protocol=None, challenges=(), now=40):
        ps = protocol or self.protocol
        seal = sign(self.cu, "apex-dependency-protocol", 9, stable_hash(ps))
        return analyze(ps, seal, self.cu[1], bundles or self.bundles, challenges,
                       self.keys, now)

    def critiques(self, r, protocol=None, refute=False):
        p = protocol or self.protocol
        out = []
        for h in p.hypotheses:
            c = Challenge(h.identity, r.memory_sha256, r.anchor_set_sha256, HEX,
                          "REFUTED" if h.identity == "base" and refute else "DECLARED_SUPPORT")
            out.append((c, sign(self.critic, "apex-dependency-challenge", 35,
                                stable_hash((stable_hash(p), c)))))
        return tuple(out)

    def test_challenge_and_inherited_refutation(self):
        r = self.run_report()
        self.assertTrue(all(n.status == "RESEARCH_REVIEW_REQUIRED" for n in r.nodes))
        clean = self.run_report(challenges=self.critiques(r))
        self.assertTrue(all(n.status == "DECLARED_EVIDENCE_REVIEWED" for n in clean.nodes))
        self.assertFalse(clean.establishes_independent_replication)
        refuted = self.run_report(challenges=self.critiques(r, refute=True))
        self.assertIn(("base", "REFUTED"), refuted.nodes[1].inherited_blockers)
        self.assertEqual(refuted.repair_frontier[0].affected_hypotheses, ("base", "dependent"))

    def test_conflict_and_cross_campaign_cycle(self):
        bundles = (self.bundles[0], self.bundle("two", self.r2, self.o2, conflict=True))
        r = self.run_report(bundles=bundles)
        self.assertIn((self.aid, "CONFLICTING_ANCHORED_RESULTS"),
                      r.nodes[1].direct_blockers)
        old = self.critiques(self.run_report())
        stale = self.run_report(bundles=bundles, challenges=old)
        self.assertIn(("base", "STALE_CHALLENGE"), stale.nodes[0].direct_blockers)
        reversed_b = (self.bundles[0], self.bundle("two", self.r2, self.o2, reverse=True))
        ps = self.make_protocol(reversed_b)
        cyclic = self.run_report(bundles=reversed_b, protocol=ps)
        self.assertEqual(set(cyclic.cyclic_or_downstream_experiments), {self.aid, self.bid})
        self.assertTrue(all(n.status == "RESEARCH_REVIEW_REQUIRED" for n in cyclic.nodes))

    def test_missing_duplicate_and_stale_evidence(self):
        r = self.run_report(challenges=self.critiques(self.run_report()), now=200)
        self.assertIn((self.aid, "INSUFFICIENT_FRESH_REVIEWER_KEYS"),
                      r.nodes[0].direct_blockers)
        with self.assertRaises(ValueError):
            self.run_report(bundles=(self.bundles[0],))
        with self.assertRaises(ValueError):
            self.run_report(challenges=self.critiques(self.run_report())*2)

    def test_cli_signed_bundles(self):
        seal = sign(self.cu, "apex-dependency-protocol", 9, stable_hash(self.protocol))
        raw = [dict(campaign=b.campaign, seal=b.seal, reviewer_key=b.reviewer.key_id,
                    observer_key=b.observer.key_id, chain=b.chain) for b in self.bundles]
        data = dict(protocol=self.protocol, seal=seal, campaigns=raw, challenges=())
        self.assertEqual(execute(json.loads(canonical_json(data)), self.keys, 40),
                         self.run_report())

    def test_agent_deterministic_new_offline_modes(self):
        t = wave22.ReplicationTests()
        t.setUp()
        f = t.f
        keys = {k[1].key_id: k[1] for k in (f.cu, f.rs, f.md, f.ob)}
        rows = [dict(forecast=p, claim=c) for p, c in t.forecasts]
        data = dict(authority="RESEARCH_ONLY", as_of_ms=600, campaign=f.c,
                    calibration=f.cp, calibration_seal=f.seal, challenge=t.policy,
                    challenge_seal=t.seal, forecaster=f.rs[1].key_id, forecasts=rows,
                    primary=f.capture, secondary=t.second())
        cal = dict(authority="RESEARCH_ONLY", as_of_ms=600, campaign=f.c, protocol=f.cp,
                   seal=f.seal, capture=f.capture, forecaster=f.rs[1].key_id, forecasts=rows)
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for mode, payload in (("capture-replication", data), ("forecast-calibration", cal)):
                raw = canonical_json(payload).encode()
                path = root/(mode+".json")
                path.write_bytes(raw)
                path.chmod(0o600)
                task = Task(mode, mode, path.name, hashlib.sha256(raw).hexdigest(), (), 1, 1)
                output = run_task(task, root, keys)
                self.assertEqual(output, run_task(task, root, keys))
                self.assertFalse(json.loads(output)["authorizes_orders"])
