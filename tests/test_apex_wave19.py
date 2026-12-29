from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from test_apex_wave5 import HEX, key, sign
from test_apex_wave9 import add, fixture

from scorpion.apex_entry_verdict import Evidence, Policy, Portfolio, Qualification, Source, review
from scorpion.apex_futures import Quote, Signal
from scorpion.apex_paper_lifecycle import GENESIS, Checkpoint, audit, initialize
from scorpion.apex_portfolio_guard import AccountLimit, AccountState, Exposure, GuardPolicy, Shock
from scorpion.apex_provider_reconcile import Snapshot
from scorpion.apex_wave19_cli import execute
from scorpion.provenance import canonical_json, stable_hash


class EntryVerdictTests(unittest.TestCase):
    def test_journal_backed_ready_and_abstention(self):
        c, approval, account, observer = fixture()
        cu, rs = key("CUSTODIAN", "cu"), key("RESEARCHER", "rs")
        src, md = key("SOURCE_OBSERVER", "src"), key("MARKET_DATA_REVIEWER", "md")
        keys = {x[1].key_id: x[1] for x in (cu, rs, src, md, account, observer)}
        intent = c.intents[0]
        policy = Policy(50, 20, 10, 10, 2, 3, 3000)
        q = Qualification(c.strategy_sha256, c.seal_sha256, HEX, 300, "PAPER_REVIEW_QUALIFIED")
        source = Source(Signal("s", "QQQ", 1, "DIRECTIONAL", 101, 105), HEX, 120, "ACTIVE")
        quote = Quote(intent.symbol, 124, 125, 1000, 1001, 20, 20)
        limit = AccountLimit(c.account, c.venue, "PAPER", HEX, 1, 500, 20, 10000, 100)
        risk_policy = GuardPolicy(10, 0, 20, 20, 10000, 1)
        shocks = (Shock("a", -5, -5), Shock("b", 5, 5),
                  Shock("c", -5, 5), Shock("d", 5, -5))
        prop = Exposure(intent.identity, c.account, intent.symbol, intent.root, intent.side,
                        intent.quantity, "PROPOSED")
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"journal.sqlite"
            initialize(path, c, approval, account[1], observer[1])
            cp = Checkpoint(stable_hash(c), 0, GENESIS)
            pc = sign(observer, "apex-paper-order-checkpoint", 118, stable_hash(cp))
            a = audit(path, c, approval, account[1], observer[1], cp, pc)
            snap = Snapshot(c.account, c.venue, "PAPER", stable_hash(c), a.report_sha256,
                            HEX, 123, c.starts_ms, (), (), (), True)
            state = AccountState(c.account, 123, 10000, 0, 0, HEX, True)
            p = Portfolio(limit, state, (), prop, shocks, risk_policy)
            rule_hash = stable_hash(((limit,), c.contracts, shocks, risk_policy))
            state_hash = stable_hash(((state,), ()))
            e = Evidence(sign(cu, "apex-entry-policy", 80, stable_hash((c.strategy_sha256, policy))),
                         sign(rs, "apex-entry-qualification", 80, stable_hash(q)),
                         sign(src, "apex-entry-source", 120, stable_hash((stable_hash(c),
                                                                         intent, source))),
                         sign(md, "apex-entry-quote", 125, stable_hash((stable_hash(c),
                                                                       intent, quote))),
                         sign(observer, "apex-provider-snapshot", 123, stable_hash(snap)),
                         sign(account, "apex-provider-audit-review", 122, a.report_sha256),
                         sign(account, "apex-portfolio-rules", 90, rule_hash),
                         sign(observer, "apex-portfolio-state", 123, state_hash),
                         sign(rs, "apex-portfolio-proposal", 126,
                              stable_hash((rule_hash, state_hash, (prop,)))))
            result = review(c, intent.identity, a, snap, source, quote, q, p, policy, e, keys, 127)
            self.assertEqual(result.disposition, "PAPER_ENTRY_READY_FOR_HUMAN_REVIEW")
            self.assertFalse(result.authorizes_orders)
            self.assertEqual(result.immediate_cross_and_fee_cents, 1500)
            self.assertEqual(result.expires_ms, 134)
            self.assertFalse(result.reserves_exposure)
            input_data = dict(journal_audit=dict(campaign=c, approval=approval,
                                               observer_key=observer[1].key_id,
                                               checkpoint=cp, checkpoint_claim=pc),
                              intent_id=intent.identity, snapshot=snap, source=source, quote=quote,
                              qualification=q, portfolio=p, policy=policy, evidence=e)
            actual = execute(json.loads(canonical_json(input_data)), keys, path, 127)
            self.assertEqual(actual, result)
            stale = review(c, intent.identity, a, snap, source, quote, q, p, policy, e, keys, 145)
            self.assertEqual(stale.disposition, "ABSTAIN")
            self.assertIn("QUOTE_NOT_CURRENT", stale.blockers)
            cancelled = replace(source, state="REVOKED")
            proof = replace(e, source_claim=sign(src, "apex-entry-source", 120,
                                                 stable_hash((stable_hash(c), intent, cancelled))))
            blocked = review(c, intent.identity, a, snap, cancelled, quote, q, p, policy,
                             proof, keys, 127)
            self.assertIn("SOURCE_NOT_ACTIVE", blocked.blockers)
            thin = replace(quote, ask_size=1)
            proof = replace(e, quote_claim=sign(md, "apex-entry-quote", 125,
                                                stable_hash((stable_hash(c), intent, thin))))
            blocked = review(c, intent.identity, a, snap, source, thin, q, p, policy,
                             proof, keys, 127)
            self.assertIn("DISPLAYED_DEPTH_SHORTFALL", blocked.blockers)
            with self.assertRaises(ValueError):
                review(c, intent.identity, a, snap, source, quote, q,
                       replace(p, proposed=replace(prop, quantity=1)), policy, e, keys, 127)
            # A journal change invalidates the old checkpoint and verdict inputs.
            reserved = add(path, (c, approval, account, observer), None, "RESERVE", "entry", 128)
            with self.assertRaises(ValueError):
                execute(json.loads(canonical_json(input_data)), keys, path, 129)

            cp2 = Checkpoint(stable_hash(c), reserved.sequence, reserved.head_sha256)
            pc2 = sign(observer, "apex-paper-order-checkpoint", 129, stable_hash(cp2))
            audited = audit(path, c, approval, account[1], observer[1], cp2, pc2)
            changed = replace(snap, observed_ms=131, audit_sha256=audited.report_sha256)
            st2 = replace(state, observed_ms=131)
            sh2 = stable_hash(((st2,), ()))
            e2 = replace(e, audit_claim=sign(account, "apex-provider-audit-review", 130,
                                            audited.report_sha256),
                         snapshot_claim=sign(observer, "apex-provider-snapshot", 131,
                                             stable_hash(changed)),
                         state_claim=sign(observer, "apex-portfolio-state", 131, sh2),
                         proposal_claim=sign(rs, "apex-portfolio-proposal", 132,
                                             stable_hash((rule_hash, sh2, (prop,)))))
            blocked = review(c, intent.identity, audited, changed, source, quote, q,
                             replace(p, state=st2), policy, e2, keys, 133)
            self.assertEqual(blocked.disposition, "ABSTAIN")
            self.assertIn("SIGNAL_ALREADY_ATTEMPTED", blocked.blockers)
            self.assertIn("CAMPAIGN_GROSS_CAP", blocked.blockers)
            self.assertIn("AMBIGUOUS_WORKING_ORDER", blocked.blockers)
