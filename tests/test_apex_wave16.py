from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from test_apex_wave5 import key, sign
from test_apex_wave6 import native_fixture
from test_apex_wave11 import fixture

from scorpion.apex_agent_memory import (
    EvidenceCampaign,
    SignedAnchor,
    memory,
    prioritize,
    snapshot,
    verify_chain,
)
from scorpion.apex_futures import Contract
from scorpion.apex_native import NS
from scorpion.apex_research_agent import Campaign, Task, initialize, inspect, run_task, step
from scorpion.apex_wave16_cli import execute
from scorpion.provenance import canonical_json, stable_hash


class AnchoredResearchTests(unittest.TestCase):
    def test_rollback_guard_real_replay_and_cross_campaign_memory(self):
        plan, segments, records, native, md, capture, _, _ = fixture()
        cu, rs, obs = (key("CUSTODIAN", "cu"), key("RESEARCHER", "rs"),
                       key("SOURCE_OBSERVER", "obs"))
        keys = {pair[1].key_id: pair[1] for pair in (cu, rs, obs, md)}
        trust = stable_hash(tuple(keys[k] for k in sorted(keys)))
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            raw = canonical_json(dict(authority="RESEARCH_ONLY", plan=plan,
                                      segments=segments, records=records,
                                      native_policy=native, capture_claim=capture,
                                      size="MICRO", quantity=10)).encode()
            source = root/"atlas.json"
            source.write_bytes(raw)
            source.chmod(0o600)
            task = Task("atlas", "atlas", source.name, hashlib.sha256(raw).hexdigest(),
                        (), 20, 1)
            fresh = Task("fresh", "atlas", "fresh.json", "a"*64, (), 10, 1)
            c = Campaign("a", (task, fresh), 2, 2, 4000, trust)
            seal = sign(cu, "apex-research-agent-seal", 2001, stable_hash(c))
            journal = root/"agent.sqlite"
            initialize(journal, c, seal, cu[1], rs[1], keys)
            backup = root/"backup"
            shutil.copy2(journal, backup)
            q = inspect(journal, c, seal, cu[1], rs[1], keys, 2100)
            a = snapshot(c, seal, cu[1], rs[1], obs[1], keys, q, (), 2100)
            anchor1 = SignedAnchor(a, sign(obs, "apex-agent-checkpoint", 2101, stable_hash(a)))
            q = step(journal, c, seal, cu[1], rs[1], keys, root, 2102)
            self.assertEqual(q.outcomes[0].state, "COMPLETE")
            b = snapshot(c, seal, cu[1], rs[1], obs[1], keys, q, (anchor1,), 2103)
            anchor2 = SignedAnchor(b, sign(obs, "apex-agent-checkpoint", 2104, stable_hash(b)))
            chain = (anchor1, anchor2)
            self.assertEqual(verify_chain(c, seal, cu[1], rs[1], obs[1], keys,
                                          chain, 2105), b)
            with self.assertRaises(ValueError):
                verify_chain(c, seal, cu[1], rs[1], obs[1], keys, (anchor2,), 2105)
            entry = EvidenceCampaign(c, seal, cu[1], rs[1], obs[1], chain)
            bundle_data = dict(campaign=c, seal=seal, reviewer_key=rs[1].key_id,
                               observer_key=obs[1].key_id, chain=chain)
            data = json.loads(canonical_json(dict(bundle=bundle_data, task="atlas")))
            check = execute("challenge", data, keys, journal, root, 2105)
            self.assertEqual(check["status"], "MATCH")
            source.write_bytes(b"{}")
            check = execute("challenge", data, keys, journal, root, 2105)
            self.assertEqual(check["status"], "REPLAY_FAILED")
            # A separate sealed campaign with the identical task fingerprint.
            c2 = replace(c, identity="b")
            s2 = sign(cu, "apex-research-agent-seal", 2105, stable_hash(c2))
            p2 = root/"second.sqlite"
            initialize(p2, c2, s2, cu[1], rs[1], keys)
            q2 = inspect(p2, c2, s2, cu[1], rs[1], keys, 2106)
            a2 = snapshot(c2, s2, cu[1], rs[1], obs[1], keys, q2, (), 2106)
            second = EvidenceCampaign(c2, s2, cu[1], rs[1], obs[1],
                                      (SignedAnchor(a2, sign(obs, "apex-agent-checkpoint",
                                                             2107, stable_hash(a2))),))
            graph = memory((entry, second), keys, 2108)
            self.assertEqual(graph.repeated_inputs, 2)
            self.assertFalse(graph.authorizes_orders)
            # Both inputs were registered in the historical roster.
            self.assertEqual(len(prioritize(c2, q2, memory((entry,), keys, 2108))), 2)
            # Replace with a pre-attempt journal: guard must prevent new reservation.
            shutil.copy2(backup, journal)

            def guard(queue):
                snapshot(c, seal, cu[1], rs[1], obs[1], keys, queue, chain, 2108)

            with self.assertRaises(ValueError):
                step(journal, c, seal, cu[1], rs[1], keys, root, 2108, guard=guard)
            self.assertEqual(inspect(journal, c, seal, cu[1], rs[1], keys, 2108).attempts, 0)

    def test_invalid_anchor_observer_and_forged_output(self):
        cu, rs, obs = (key("CUSTODIAN", "cu"), key("RESEARCHER", "rs"),
                       key("SOURCE_OBSERVER", "obs"))
        keys = {pair[1].key_id: pair[1] for pair in (cu, rs, obs)}
        trust = stable_hash(tuple(keys[k] for k in sorted(keys)))
        t = Task("a", "atlas", "missing.json", "a"*64, (), 1, 1)
        c = Campaign("c", (t,), 1, 1, 100, trust)
        seal = sign(cu, "apex-research-agent-seal", 10, stable_hash(c))
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"state"
            initialize(path, c, seal, cu[1], rs[1], keys)
            q = step(path, c, seal, cu[1], rs[1], keys, Path(d), 20)
            a = snapshot(c, seal, cu[1], rs[1], obs[1], keys, q, (), 21)
            proof = sign(obs, "apex-agent-checkpoint", 22, stable_hash(a))
            with self.assertRaises(ValueError):
                verify_chain(c, seal, cu[1], rs[1], rs[1], keys, (SignedAnchor(a, proof),), 23)
            forged = replace(a, outcomes=(replace(a.outcomes[0], state="COMPLETE",
                                                 output_sha256="b"*64),))
            with self.assertRaises(ValueError):
                verify_chain(c, seal, cu[1], rs[1], obs[1], keys,
                             (SignedAnchor(forged, proof),), 23)


    def test_agent_native_cross_market_dispatch(self):
        plan, _, _, segments, records, policy = native_fixture()
        plan = replace(plan, contracts=(*plan.contracts,
                                        Contract("ES", "ESH2027", 1, 300000000, 200)))
        nq = segments[0]
        peer = tuple(replace(r, segment="ESH2027", instrument_id=3)
                     for r in records if r.segment == nq.identity)
        es = replace(nq, identity="ESH2027", symbol="ESH2027", instrument_id=3,
                     normalized_records_sha256=stable_hash(peer))
        md = key("MARKET_DATA_REVIEWER", "md")
        segs, rows = (*segments, es), (*records, *peer)
        proof = sign(md, "apex-native-capture-review", 300,
                     stable_hash((plan.contracts, segs, stable_hash(rows))))
        raw = canonical_json(dict(authority="RESEARCH_ONLY", plan=plan, segments=segs,
                                  records=rows, capture_claim=proof, native_policy=policy,
                                  lag_policy=dict(start_ns=100*NS, end_ns=190*NS,
                                                  interval_ns=10*NS, max_lag_steps=1,
                                                  min_pairs=4),
                                  nq_symbol="NQH2027", es_symbol="ESH2027")).encode()
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            path = root/"lag.json"
            path.write_bytes(raw)
            path.chmod(0o600)
            t = Task("lag", "lag", path.name, hashlib.sha256(raw).hexdigest(), (), 1, 1)
            report = json.loads(run_task(t, root, {md[1].key_id: md[1]}))
            self.assertEqual(report["cells"][1]["status"], "DESCRIPTIVE_ONLY")
            self.assertFalse(report["establishes_causal_lead_lag"])
            self.assertFalse(report["authorizes_orders"])
            with self.assertRaises(ValueError):
                replace(t, mode="download")
