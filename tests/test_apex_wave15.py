from __future__ import annotations

import hashlib
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from test_apex_wave5 import HEX, key, sign
from test_apex_wave9 import roundtrip
from test_apex_wave11 import POLICIES, fixture

from scorpion.apex_execution_fingerprint import Policy as FingerprintPolicy
from scorpion.apex_execution_fingerprint import evaluate as fingerprint_review
from scorpion.apex_execution_markout import MarkoutPolicy, analyze
from scorpion.apex_intraday_paper import BookMark
from scorpion.apex_native import NS
from scorpion.apex_path_integrity import review as path_review
from scorpion.apex_redundancy import Policy, evaluate
from scorpion.apex_research_agent import (
    Campaign,
    Task,
    initialize,
    inspect,
    result,
    review_material,
    review_task,
    step,
)
from scorpion.apex_runner_native import Session, run_paths
from scorpion.provenance import canonical_json, stable_hash


class RedundancyTests(unittest.TestCase):
    def test_equivalent_paths_not_distinct_alpha(self):
        plan, _, _, native, _, _, admitted, _ = fixture()
        policies = (POLICIES[0], replace(POLICIES[0], name="clone"), POLICIES[1])
        runner = run_paths(plan, admitted, native, policies, "MICRO")
        audited = path_review(plan, admitted, native, policies, "MICRO", runner)
        policy = Policy((Session("first", 80*NS, 220*NS, ("call-1",)),
                         Session("second", 1080*NS, 1220*NS, ("second",))),
                        ("base", "clone", "split"), 10000, 2)
        cu, rs = key("CUSTODIAN", "cu"), key("RESEARCHER", "rs")
        family = stable_hash((stable_hash(plan), runner.policy_sha256, policy))
        seal = sign(cu, "apex-redundancy-seal", 10, family)
        proof = sign(rs, "apex-redundancy-review", 2200,
                     stable_hash((family, runner.report_sha256, audited.report_sha256)))
        report = evaluate(plan, runner, audited, policy, seal, cu[1], proof, rs[1])
        clone = next(p for p in report.pairs if (p.left, p.right, p.delay_ms, p.stress_ticks)
                     == ("base", "clone", 0, 0))
        split = next(p for p in report.pairs if (p.left, p.right, p.delay_ms, p.stress_ticks)
                     == ("base", "split", 0, 0))
        self.assertEqual(clone.state, "OBSERVED_PATH_EQUIVALENCE")
        self.assertEqual(clone.exact_path_matches, 2)
        self.assertEqual(split.state, "DISTINCT_MODELED_PATHS")
        self.assertFalse(report.authorizes_strategy_retirement)
        with self.assertRaises(ValueError):
            evaluate(plan, runner, replace(audited, invalid=1), policy, seal, cu[1], proof, rs[1])


class AgentTests(unittest.TestCase):
    def test_actual_replay_budget_review_dependency_and_tamper(self):
        plan, segments, records, native, md, capture, _, _ = fixture()
        cu, rs = key("CUSTODIAN", "cu"), key("RESEARCHER", "rs")
        keys = {p[1].key_id: p[1] for p in (cu, rs, md)}
        trust = stable_hash(tuple(keys[k] for k in sorted(keys)))
        common = dict(authority="RESEARCH_ONLY", plan=plan, segments=segments, records=records,
                      native_policy=native, capture_claim=capture, size="MICRO")
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)

            def write(name, content):
                payload = canonical_json(content).encode()
                path = root/name
                path.write_bytes(payload)
                path.chmod(0o600)
                return hashlib.sha256(payload).hexdigest()

            a = Task("a", "atlas", "atlas.json", write("atlas.json", dict(common, quantity=10)),
                     (), 10, 2)
            b = Task("b", "integrity", "integrity.json",
                     write("integrity.json", dict(common, policies=POLICIES)), ("a",), 20, 2)
            c = Campaign("campaign", (a, b), 4, 2, 3000, trust)
            seal = sign(cu, "apex-research-agent-seal", 2001, stable_hash(c))
            path = root/"agent.sqlite"
            initialize(path, c, seal, cu[1], rs[1], keys)
            q = step(path, c, seal, cu[1], rs[1], keys, root, 2100)
            self.assertEqual(q.outcomes[0].state, "COMPLETE")
            self.assertIsNone(q.next_task)
            self.assertIn("INDEPENDENT_REVIEW_REQUIRED", q.blockers)
            packet = result(path, c, seal, cu[1], rs[1], keys, "a", 2100)
            self.assertEqual(packet["result"]["authority"], "CAPTURE_DIAGNOSTICS_ONLY")
            proof = sign(rs, "apex-research-agent-review", 2101,
                         review_material(c, a, q.outcomes[0].output_sha256, True))
            q = review_task(path, c, seal, cu[1], rs[1], keys, "a", True, proof, 2101)
            self.assertEqual(q.next_task, "b")
            q = step(path, c, seal, cu[1], rs[1], keys, root, 2102)
            self.assertEqual(q.outcomes[1].state, "COMPLETE")
            self.assertEqual(q.consumed_units, 4)
            self.assertIn("ATTEMPT_OR_WORK_CAP", q.blockers)
            self.assertIsNone(q.next_task)
            self.assertFalse(q.authorizes_orders)
            with closing(sqlite3.connect(path)) as db:
                db.execute("UPDATE jobs SET result='{}' WHERE id='b'")
                db.commit()
            with self.assertRaises(ValueError):
                inspect(path, c, seal, cu[1], rs[1], keys, 2103)
        with self.assertRaises(ValueError):
            replace(a, mode="download")
        with self.assertRaises(ValueError):
            replace(c, tasks=(replace(a, depends=("b",)), b))

    def test_missing_input_consumes_budget_without_retry(self):
        cu, rs = key("CUSTODIAN", "cu"), key("RESEARCHER", "rs")
        keys = {p[1].key_id: p[1] for p in (cu, rs)}
        trust = stable_hash(tuple(keys[k] for k in sorted(keys)))
        task = Task("a", "atlas", "missing.json", "a"*64, (), 10, 1)
        c = Campaign("campaign", (task,), 2, 2, 100, trust)
        seal = sign(cu, "apex-research-agent-seal", 10, stable_hash(c))
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"agent.sqlite"
            initialize(path, c, seal, cu[1], rs[1], keys)
            q = step(path, c, seal, cu[1], rs[1], keys, Path(d), 20)
            self.assertEqual(q.outcomes[0].state, "FAILED")
            self.assertEqual(q.consumed_units, 1)
            self.assertIsNone(q.next_task)
            self.assertEqual(step(path, c, seal, cu[1], rs[1], keys, Path(d), 21).attempts, 1)


class FingerprintTests(unittest.TestCase):
    def test_observed_quote_cost_and_unknown_arrival(self):
        with tempfile.TemporaryDirectory() as d:
            args, audit, _, _ = roundtrip(Path(d)/"journal")
        c, _, _, observer = args
        cu, rs = key("CUSTODIAN", "cu"), key("RESEARCHER", "rs")
        md = key("MARKET_DATA_REVIEWER", "md")
        fills = audit.fills
        mark_policy = MarkoutPolicy((10,), 5)
        books = (BookMark(139, "MNQH2027", 137, 138, 998, 999, HEX),
                 BookMark(149, "MNQH2027", 147, 148, 1001, 1002, HEX))
        scope = stable_hash((c, mark_policy))
        fc = sign(observer, "apex-markout-fills", 600, stable_hash((scope, fills)))
        qc = sign(md, "apex-markout-books", 600, stable_hash((scope, books)))
        mark = analyze(c, fills, books, mark_policy, fc, observer[1], qc, md[1])
        policy = FingerprintPolicy((1, 10), 500, 10000, 2)
        family = stable_hash((stable_hash(c), policy))
        seal = sign(cu, "apex-fingerprint-seal", 90, family)
        proof = sign(rs, "apex-fingerprint-review", 601,
                     stable_hash((family, stable_hash(fills), mark.report_sha256)))
        result = fingerprint_review(c, fills, mark, policy, seal, cu[1], proof, rs[1])
        entry, exit = result.groups
        self.assertEqual((entry.leg, entry.adverse_quantile_upper_cents), ("ENTRY", 50))
        self.assertEqual((exit.leg, exit.adverse_quantile_lower_cents,
                          exit.adverse_quantile_upper_cents), ("EXIT", 0, 500))
        self.assertIn("UNKNOWN_ARRIVAL_BENCHMARK", exit.blockers)
        self.assertFalse(result.establishes_causal_latency_effect)
