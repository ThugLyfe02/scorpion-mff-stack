"""Offline operator interface for durable research and execution learning memory."""
from __future__ import annotations

import argparse
import hashlib
from contextlib import closing
from pathlib import Path
from typing import Any

from . import institutional_broker_authority as broker_authority
from . import institutional_capital_qualification as capital
from . import institutional_decay_atlas as decay
from . import institutional_economic_graph as economics
from . import institutional_economic_observatory as observatory
from . import institutional_ensemble as ensemble
from . import institutional_execution_memory as execution_memory
from . import institutional_execution_regret as regret
from . import institutional_execution_transfer as transfer
from . import institutional_failure_memory as failure_memory
from . import institutional_integrity as integrity
from . import institutional_learning_rules as learning_rules
from . import institutional_margin_calibration as margin_calibration
from . import institutional_model_audit as audit
from . import institutional_portfolio_stress as stress
from . import institutional_regime_qualification as regime
from . import institutional_research_allocation as allocation
from . import institutional_research_frontier as frontier
from . import institutional_research_portfolio as portfolio
from . import institutional_revocation_delivery as revocation
from . import institutional_solvency_twin as solvency
from . import institutional_transfer_passport as passport
from . import screenshot_replay as screen_replay
from . import screenshot_shadow_campaign as screen_shadow
from . import screenshot_trade_intelligence as screenshot
from .execution_meta_labels import _fields
from .institutional_asset_catalog import (
    catalog,
    claim_status,
    execution_profile,
    execution_regime_profile,
)
from .institutional_asset_journal import _scan, append
from .institutional_capture_spool import _object
from .institutional_compounding_cli import _source, execute
from .institutional_evidence_vault import _read
from .institutional_filings import MAX_NS
from .institutional_regime_qualification import REGISTERED_INPUT, qualify
from .market_asset_memory import _connect
from .market_intelligence_assets import digest, integer
from .paper_artifact_io import publish_private_artifact
from .provenance import canonical_json, stable_hash


def run(path: Path, expected: str, manifest: dict[str, Any], *,
        as_of_ns: int) -> tuple[dict[str, Any], str]:
    integer(as_of_ns, 1, MAX_NS)
    if manifest.get("authority") != "RESEARCH_ONLY":
        raise ValueError("memory manifest scope")
    schema = manifest.get("schema")
    base = {"schema", "authority"}
    if schema in (margin_calibration.PLAN, margin_calibration.REPORT):
        with closing(_connect(path)) as db, db:
            db.execute("BEGIN")
            _, _, registry = _scan(db, expected)
        if schema == margin_calibration.PLAN:
            if manifest["frozen_ns"] != as_of_ns:
                raise ValueError("margin calibration freeze clock")
            return {"schema": "scorpion.margin-calibration-registration.v1",
                    "authority": "RESEARCH_ONLY", "plan_sha256": stable_hash(manifest),
                    "authorizes_orders": False}, append(path, expected, manifest)
        _fields(manifest, base)
        return margin_calibration.report(registry, head=expected, as_of_ns=as_of_ns), expected
    if schema == failure_memory.INPUT:
        _fields(manifest, base)
        with closing(_connect(path)) as db, db:
            db.execute("BEGIN")
            _, _, registry = _scan(db, expected)
        return failure_memory.report(registry, head=expected, as_of_ns=as_of_ns), expected
    if schema in (screen_replay.POLICY, screen_replay.OUTCOME, screen_replay.STATUS):
        with closing(_connect(path)) as db, db:
            db.execute("BEGIN")
            _, _, registry = _scan(db, expected)
        if schema == screen_replay.POLICY:
            if manifest["frozen_ns"] != as_of_ns:
                raise ValueError("replay policy clock")
            screen_replay.register(manifest, registry)
            return {"schema": "scorpion.screenshot-replay-registration.v1",
                    "authority": "RESEARCH_ONLY", "policy_sha256": stable_hash(manifest),
                    "authorizes_orders": False}, append(path, expected, manifest)
        if schema == screen_replay.OUTCOME:
            if manifest["as_of_ns"] != as_of_ns:
                raise ValueError("replay outcome clock")
            return screen_replay.evaluate(manifest, registry), append(path, expected, manifest)
        _fields(manifest, base)
        return screen_replay.status(registry, head=expected, as_of_ns=as_of_ns), expected
    if schema in (screen_shadow.POLICY, screen_shadow.BOOK, screen_shadow.STATUS, screen_shadow.AUTO):
        with closing(_connect(path)) as db, db:
            db.execute("BEGIN")
            _, _, registry = _scan(db, expected)
        if schema == screen_shadow.POLICY:
            if manifest["frozen_ns"] != as_of_ns:
                raise ValueError("shadow campaign registration clock")
            return {"schema": "scorpion.shadow-campaign-registration.v1",
                    "authority": "RESEARCH_ONLY", "campaign_sha256": stable_hash(manifest),
                    "authorizes_orders": False}, append(path, expected, manifest)
        if schema == screen_shadow.AUTO:
            if manifest["evidence"]["as_of_ns"] != as_of_ns:
                raise ValueError("auto shadow clock")
            report = screen_shadow.auto(manifest, registry)
            return report, append(path, expected, manifest)
        if schema == screen_shadow.BOOK:
            if manifest["as_of_ns"] != as_of_ns:
                raise ValueError("shadow booking clock")
            return screen_shadow.book(manifest, registry), append(path, expected, manifest)
        _fields(manifest, base)
        return screen_shadow.status(registry, head=expected, as_of_ns=as_of_ns), expected
    if schema in (revocation.PREVIEW, revocation.DELIVER):
        with closing(_connect(path)) as db, db:
            db.execute("BEGIN")
            _, _, registry = _scan(db, expected)
        if schema == revocation.PREVIEW:
            _fields(manifest, base | {"receiver_policy", "receiver_pin"})
            return revocation.preview(registry, manifest["receiver_policy"], manifest["receiver_pin"],
                                      head=expected, as_of_ns=as_of_ns), expected
        return revocation.deliver(registry, manifest, head=expected, as_of_ns=as_of_ns), expected
    if schema in (screenshot.POLICY, screenshot.ENTRY, screenshot.LOOKUP):
        with closing(_connect(path)) as db, db:
            db.execute("BEGIN")
            _, _, registry = _scan(db, expected)
        if as_of_ns < registry.last_clock:
            raise ValueError("screenshot clock regression")
        if schema == screenshot.POLICY:
            if manifest["frozen_ns"] != as_of_ns:
                raise ValueError("screenshot registration clock")
            head = append(path, expected, manifest)
            return {"schema": "scorpion.screenshot-registration.v1",
                    "authority": "RESEARCH_ONLY", "policy_sha256": stable_hash(manifest),
                    "authorizes_orders": False}, head
        if registry.screenshot_policy is None:
            raise ValueError("screenshot policy absent")
        if schema == screenshot.ENTRY:
            if manifest["as_of_ns"] != as_of_ns:
                raise ValueError("screenshot admission clock")
            result = screenshot.evaluate(registry.screenshot_policy, manifest)
            return result, append(path, expected, manifest)
        _fields(manifest, base | {"report_sha256"})
        pin = digest(manifest["report_sha256"])
        row = registry.screenshot_results.get(pin)
        if row is None:
            raise ValueError("screenshot report not found")
        candidate = row["candidate"]
        blocked = integrity.blocked(registry)
        state = ("QUARANTINED" if pin in blocked or (
                    candidate is not None and candidate["intent_id"] in blocked)
                 else "ABSTAIN" if candidate is None
                 else "EXPIRED" if as_of_ns >= candidate["expires_ns"] else "REVIEW_ONLY")
        view = {"schema": "scorpion.screenshot-lookup.v1", "authority": "RESEARCH_ONLY",
                "journal_head": expected, "as_of_ns": as_of_ns, "evidence_sha256": pin,
                "status": state, "candidate": candidate if state == "REVIEW_ONLY" else None,
                "authorizes_orders": False, "authorizes_live_trading": False}
        return {**view, "report_sha256": stable_hash(view)}, expected
    if schema == broker_authority.CHALLENGE:
        if manifest["challenge"]["frozen_ns"] != as_of_ns:
            raise ValueError("broker challenge freeze mismatch")
        head = append(path, expected, manifest)
        return {"schema": "scorpion.broker-challenge-registration.v1", "authority": "RESEARCH_ONLY",
                "challenge_sha256": stable_hash(manifest["challenge"]),
                "authorizes_orders": False}, head
    if schema == broker_authority.FINALIZE:
        _fields(manifest, base | {"manifest"})
        inner = manifest["manifest"]
        receipt = broker_authority.evaluate(inner, head=inner["challenge"]["journal_head"],
                                            as_of_ns=as_of_ns)
        entry = {"schema": broker_authority.ENTRY, "authority": "RESEARCH_ONLY",
                 "manifest": inner, "as_of_ns": as_of_ns}
        head = append(path, expected, entry)
        return broker_authority.admitted(receipt), head
    if schema in (broker_authority.INPUT, observatory.FRAGILITY, observatory.OPPORTUNITY):
        with closing(_connect(path)) as db, db:
            db.execute("BEGIN")
            _, _, registry = _scan(db, expected)
        if as_of_ns < registry.last_clock:
            raise ValueError("observatory clock regression")
        if schema == broker_authority.INPUT:
            return broker_authority.evaluate(manifest, head=expected, as_of_ns=as_of_ns), expected
        if schema == observatory.FRAGILITY:
            return observatory.fragility(registry, manifest, head=expected,
                                        as_of_ns=as_of_ns), expected
        _fields(manifest, base)
        return observatory.opportunity(registry, head=expected, as_of_ns=as_of_ns), expected
    if schema in (integrity.POLICY, integrity.INCIDENT, "scorpion.dependency-cartography-input.v1"):
        with closing(_connect(path)) as db, db:
            db.execute("BEGIN")
            _, _, registry = _scan(db, expected)
        if schema == "scorpion.dependency-cartography-input.v1":
            _fields(manifest, base)
            return integrity.report(registry, head=expected, as_of_ns=as_of_ns), expected
        clock = (manifest["frozen_ns"] if schema == integrity.POLICY
                 else manifest["receipt"]["reviewed_ns"])
        if clock != as_of_ns:
            raise ValueError("quarantine clock mismatch")
        return {"schema": "scorpion.quarantine-admission.v1", "authority": "RESEARCH_ONLY",
                "payload_sha256": stable_hash(manifest), "authorizes_orders": False}, append(
                    path, expected, manifest)
    if schema in (frontier.CAPACITY_INPUT, frontier.GENEALOGY_INPUT, solvency.INPUT,
                  solvency.COMPARE_INPUT):
        with closing(_connect(path)) as db, db:
            db.execute("BEGIN")
            _, _, registry = _scan(db, expected)
        if as_of_ns < registry.last_clock:
            raise ValueError("institutional research clock regression")
        if schema == solvency.INPUT:
            return solvency.assess(manifest, head=expected, as_of_ns=as_of_ns), expected
        if schema == solvency.COMPARE_INPUT:
            return solvency.compare(manifest, head=expected, as_of_ns=as_of_ns), expected
        if schema == frontier.CAPACITY_INPUT:
            return frontier.capacity(registry, manifest, head=expected, as_of_ns=as_of_ns), expected
        return frontier.genealogy(registry, manifest, head=expected, as_of_ns=as_of_ns), expected
    if schema in (passport.POLICY, passport.PREVIEW, passport.FINALIZE, passport.EXPORT):
        with closing(_connect(path)) as db, db:
            db.execute("BEGIN")
            _, _, registry = _scan(db, expected)
        if as_of_ns < registry.last_clock:
            raise ValueError("passport clock regression")
        if schema == passport.POLICY:
            if manifest["frozen_ns"] != as_of_ns:
                raise ValueError("passport registration requires freeze clock")
            head = append(path, expected, manifest)
            return {"schema": "scorpion.transfer-passport-registration.v1",
                    "authority": "RESEARCH_ONLY", "policy_sha256": stable_hash(manifest),
                    "authorizes_orders": False}, head
        passport_pin = digest(manifest["policy_sha256"])
        passport_policy = registry.passport_policies.get(passport_pin)
        if passport_policy is None or passport_pin in integrity.blocked(registry):
            raise ValueError("passport unknown policy")
        if schema == passport.EXPORT:
            _fields(manifest, base | {"policy_sha256"})
            passport_entry = registry.passport_entries.get(passport_pin)
            if passport_entry is None or stable_hash(passport_entry) in integrity.blocked(registry):
                raise ValueError("passport requires signed review")
            integer(as_of_ns, passport_entry["receipt"]["reviewed_ns"],
                    passport_policy["expires_ns"]-1)
            return passport_entry, expected
        keys = base | {"policy_sha256", "decision"}
        _fields(manifest, keys if schema == passport.PREVIEW else keys | {"signature"})
        if passport_pin in registry.passport_entries:
            raise ValueError("passport already finalized")
        passport_receipt = passport.receipt(passport_policy, registry, reviewed_ns=as_of_ns,
                                            decision=manifest["decision"])
        if schema == passport.PREVIEW:
            return passport_receipt, expected
        signed_passport = {"schema": passport.ENTRY, "authority": "RESEARCH_ONLY",
                           "receipt": passport_receipt, "signature": manifest["signature"]}
        return signed_passport, append(path, expected, signed_passport)
    if schema in (transfer.PLAN, transfer.FINALIZE, transfer.YIELD_INPUT, stress.INPUT):
        with closing(_connect(path)) as db, db:
            db.execute("BEGIN")
            _, _, registry = _scan(db, expected)
        if as_of_ns < registry.last_clock:
            raise ValueError("transfer or stress clock regression")
        if schema == stress.INPUT:
            return stress.simulate(manifest, head=expected, as_of_ns=as_of_ns), expected
        if schema == transfer.YIELD_INPUT:
            _fields(manifest, base)
            return transfer.yield_report(registry, head=expected, as_of_ns=as_of_ns), expected
        if schema == transfer.PLAN:
            if as_of_ns != manifest["frozen_ns"]:
                raise ValueError("transfer registration requires freeze clock")
            head = append(path, expected, manifest)
            return {"schema": "scorpion.execution-transfer-registration.v1",
                    "authority": "RESEARCH_ONLY", "plan_sha256": stable_hash(manifest),
                    "authorizes_orders": False}, head
        _fields(manifest, base | {"plan_sha256"})
        transfer_pin = digest(manifest["plan_sha256"])
        transfer_plan = registry.transfer_plans.get(transfer_pin)
        if transfer_plan is None or transfer_pin in registry.transfer_results:
            raise ValueError("transfer plan unregistered or finalized")
        transfer_report = transfer.assess(transfer_plan, registry, as_of_ns=as_of_ns)
        return transfer_report, append(path, expected, transfer_report)
    if schema == allocation.INPUT:
        with closing(_connect(path)) as db, db:
            db.execute("BEGIN")
            _, _, registry = _scan(db, expected)
        return allocation.advise(registry, manifest, head=expected, as_of_ns=as_of_ns), expected
    if schema in (portfolio.POLICY, portfolio.RESERVE, portfolio.SETTLE):
        if schema == portfolio.POLICY:
            clock = manifest["frozen_ns"]
        elif schema == portfolio.RESERVE:
            clock = manifest["learning_plan"]["benchmark_plan"]["declared_freeze_ns"]
        else:
            clock = manifest["receipt"]["metered_ns"]
        if clock != as_of_ns:
            raise ValueError("portfolio manifest clock mismatch")
        head = append(path, expected, manifest)
        return {"schema": "scorpion.portfolio-admission.v1", "authority": "RESEARCH_ONLY",
                "payload_sha256": stable_hash(manifest), "authorizes_orders": False}, head
    if schema == "scorpion.research-portfolio-report-input.v1":
        _fields(manifest, base)
        with closing(_connect(path)) as db, db:
            db.execute("BEGIN")
            _, _, registry = _scan(db, expected)
        if as_of_ns < registry.last_clock:
            raise ValueError("portfolio clock regression")
        return registry.portfolio.report(registry.learning_plans, registry.learning_results,
                                         as_of_ns=as_of_ns, head=expected), expected
    if schema in (learning_rules.PLAN, execution_memory.PLAN):
        if schema == learning_rules.PLAN:
            _, inner = learning_rules.validate_learning_plan(manifest)
            freeze = inner["declared_freeze_ns"]
        else:
            inner, _ = execution_memory.validate_plan(manifest)
            freeze = inner["frozen_ns"]
        # Operator cannot register an already elapsed declared freeze via CLI.
        # External timestamp witness still required for prospective claims.
        if freeze != as_of_ns:
            raise ValueError("memory registration requires declared freeze clock")
        head = append(path, expected, manifest)
        return {"schema": "scorpion.memory-registration.v1", "authority": "RESEARCH_ONLY",
                "plan_sha256": stable_hash(manifest), "authorizes_orders": False}, head
    if schema == "scorpion.learning-finalize-input.v1":
        _fields(manifest, base | {"learning_plan_sha256", "evidence"})
        pin = digest(manifest["learning_plan_sha256"])
        with closing(_connect(path)) as db, db:
            db.execute("BEGIN")
            _, _, registry = _scan(db, expected)
        plan = registry.learning_plans.get(pin)
        if plan is None:
            raise ValueError("memory learning plan not found")
        result = learning_rules.resolve(plan, manifest["evidence"], as_of_ns)
        return result, append(path, expected, result)
    if schema == "scorpion.execution-memory-finalize-input.v1":
        _fields(manifest, base | {"memory_plan_sha256", "observation", "captures",
                                 "calibration_as_of_ns", "archive_review", "archive_signature"})
        pin = digest(manifest["memory_plan_sha256"])
        with closing(_connect(path)) as db, db:
            db.execute("BEGIN")
            _, _, registry = _scan(db, expected)
        registered = registry.execution_plans.get(pin)
        if registered is None:
            raise ValueError("memory execution plan not found")
        calibration_clock = integer(manifest["calibration_as_of_ns"], 1, as_of_ns)
        integer(manifest["archive_review"]["reviewed_ns"], calibration_clock, as_of_ns)
        calibration_manifest = {"schema": "scorpion.twin-calibration-input.v1",
                                "authority": "RESEARCH_ONLY", "captures": manifest["captures"],
                                "plan": registered["plan"], "plan_pin": registered["plan_pin"],
                                "observation": manifest["observation"],
                                "supervisor_key": registered["supervisor_key"],
                                "observer_key": registered["observer_key"],
                                "account_pin": registered["account_pin"]}
        # Recompute from the original pinned capture journals, not an imported report.
        report = execute(calibration_manifest, calibration_clock)
        result = {"schema": execution_memory.RESULT, "authority": "RESEARCH_ONLY",
                  "memory_plan_sha256": pin, "observation": manifest["observation"],
                  "report": report, "archive_review": manifest["archive_review"],
                  "archive_signature": manifest["archive_signature"]}
        return result, append(path, expected, result)
    if schema in (capital.POLICY, capital.REPLAY_PREVIEW, capital.REPLAY_FINALIZE,
                  capital.FINALIZE, economics.INPUT):
        with closing(_connect(path)) as db, db:
            db.execute("BEGIN")
            _, _, registry = _scan(db, expected)
        if as_of_ns < registry.last_clock:
            raise ValueError("capital memory clock regression")
        if schema == economics.INPUT:
            _fields(manifest, base | {"model_revision_sha256", "account_pin", "data_class"})
            return economics.graph(registry, revision=manifest["model_revision_sha256"],
                                   account=manifest["account_pin"], data_class=manifest["data_class"],
                                   head=expected, as_of_ns=as_of_ns), expected
        if schema == capital.POLICY:
            if as_of_ns != manifest["frozen_ns"]:
                raise ValueError("capital registration requires freeze clock")
            head = append(path, expected, manifest)
            return {"schema": "scorpion.capital-registration.v1", "authority": "RESEARCH_ONLY",
                    "policy_sha256": stable_hash(manifest), "authorizes_orders": False}, head
        policy_pin = digest(manifest["policy_sha256"])
        capital_policy = registry.capital_policies.get(policy_pin)
        if capital_policy is None or policy_pin in registry.capital_results:
            raise ValueError("capital policy unregistered or finalized")
        if schema == capital.FINALIZE:
            _fields(manifest, base | {"policy_sha256"})
            capital_report = capital.assess(capital_policy, registry, as_of_ns=as_of_ns)
            return capital_report, append(path, expected, capital_report)
        required = base | {"policy_sha256", "regret_plan_sha256", "captures", "reviewed_ns"}
        _fields(manifest, required if schema == capital.REPLAY_PREVIEW else required | {"signature"})
        capital_sources = manifest["captures"]
        if not isinstance(capital_sources, list) or not 1 <= len(capital_sources) <= 16:
            raise ValueError("capital capture roster bounds")
        capital_captures = {}
        for row in capital_sources:
            source = _source(row)
            if source.policy_pin in capital_captures:
                raise ValueError("capital duplicate capture policy")
            capital_captures[source.policy_pin] = source
        reviewed_ns = integer(manifest["reviewed_ns"], registry.last_clock, as_of_ns)
        replay_pin = digest(manifest["regret_plan_sha256"])
        receipt = capital.replay(capital_policy, replay_pin, registry, capital_captures,
                                 reviewed_ns=reviewed_ns)
        if schema == capital.REPLAY_PREVIEW:
            return receipt, expected
        witness = {"schema": capital.REPLAY, "authority": "RESEARCH_ONLY",
                   "receipt": receipt, "signature": manifest["signature"]}
        return receipt, append(path, expected, witness)
    if schema in (regret.PLAN, regret.PREVIEW, regret.FINALIZE):
        with closing(_connect(path)) as db, db:
            db.execute("BEGIN")
            _, _, registry = _scan(db, expected)
        if as_of_ns < registry.last_clock:
            raise ValueError("regret memory clock regression")
        if schema == regret.PLAN:
            if as_of_ns != manifest["frozen_ns"]:
                raise ValueError("regret registration requires freeze clock")
            head = append(path, expected, manifest)
            return {"schema": "scorpion.regret-registration.v1", "authority": "RESEARCH_ONLY",
                    "plan_sha256": stable_hash(manifest), "authorizes_orders": False}, head
        keys = base | {"regret_plan_sha256", "captures", "replay_as_of_ns"}
        _fields(manifest, keys if schema == regret.PREVIEW else keys | {"review", "signature"})
        regret_plan_pin = digest(manifest["regret_plan_sha256"])
        regret_plan = registry.regret_plans.get(regret_plan_pin)
        if regret_plan is None or regret_plan_pin in registry.regret_results:
            raise ValueError("regret plan unregistered or finalized")
        parent_pin = regret_plan["memory_plan_sha256"]
        parent_entry = registry.execution_entries.get(parent_pin)
        if parent_entry is None:
            raise ValueError("regret parent not finalized")
        sources = manifest["captures"]
        if not isinstance(sources, list) or not 1 <= len(sources) <= 16:
            raise ValueError("regret capture roster bounds")
        captures = {}
        for row in sources:
            source = _source(row)
            if source.policy_pin in captures:
                raise ValueError("regret duplicate capture policy")
            captures[source.policy_pin] = source
        replay_clock = integer(manifest["replay_as_of_ns"], registry.last_clock, as_of_ns)
        regret_report = regret.derive(regret_plan, registry.execution_plans[parent_pin],
                                      parent_entry, captures, as_of_ns=replay_clock)
        if schema == regret.PREVIEW:
            return regret_report, expected
        integer(manifest["review"]["reviewed_ns"], replay_clock, as_of_ns)
        regret_entry = {"schema": regret.RESULT, "authority": "RESEARCH_ONLY",
                        "regret_plan_sha256": regret_plan_pin, "report": regret_report,
                        "review": manifest["review"], "signature": manifest["signature"]}
        return regret_report, append(path, expected, regret_entry)
    if schema in (decay.POLICY, decay.INPUT):
        with closing(_connect(path)) as db, db:
            db.execute("BEGIN")
            _, _, registry = _scan(db, expected)
        if as_of_ns < registry.last_clock:
            raise ValueError("decay memory clock regression")
        if schema == decay.POLICY:
            if as_of_ns != manifest["frozen_ns"]:
                raise ValueError("decay registration requires freeze clock")
            head = append(path, expected, manifest)
            return {"schema": "scorpion.ensemble-decay-registration.v1",
                    "authority": "RESEARCH_ONLY", "policy_sha256": stable_hash(manifest),
                    "authorizes_orders": False}, head
        _fields(manifest, base | {"policy_sha256"})
        decay_policy = registry.decay_policies.get(digest(manifest["policy_sha256"]))
        if decay_policy is None:
            raise ValueError("decay policy not registered")
        return decay.assess(decay_policy, registry.ensemble_plans,
                            registry.ensemble_results, head=expected, as_of_ns=as_of_ns), expected
    if schema in (ensemble.PLAN, ensemble.FINALIZE_INPUT, ensemble.HISTORY_INPUT):
        with closing(_connect(path)) as db, db:
            db.execute("BEGIN")
            _, _, registry = _scan(db, expected)
        if as_of_ns < registry.last_clock:
            raise ValueError("ensemble memory clock regression")
        if schema == ensemble.PLAN:
            if as_of_ns != manifest["benchmark"]["declared_freeze_ns"]:
                raise ValueError("ensemble registration requires freeze clock")
            head = append(path, expected, manifest)
            return {"schema": "scorpion.ensemble-registration.v1", "authority": "RESEARCH_ONLY",
                    "plan_sha256": stable_hash(manifest), "authorizes_orders": False}, head
        if schema == ensemble.HISTORY_INPUT:
            _fields(manifest, base | {"claim_sha256"})
            return ensemble.history(manifest["claim_sha256"], registry.ensemble_plans,
                                    registry.ensemble_results, registry.audit_plans,
                                    registry.audit_results, head=expected,
                                    as_of_ns=as_of_ns), expected
        _fields(manifest, base | {"ensemble_plan_sha256", "evidence"})
        ensemble_plan = registry.ensemble_plans.get(digest(manifest["ensemble_plan_sha256"]))
        if ensemble_plan is None:
            raise ValueError("ensemble plan not registered")
        ensemble_result = ensemble.resolve(ensemble_plan, manifest["evidence"], as_of_ns)
        return ensemble_result, append(path, expected, ensemble_result)
    if schema in (audit.PLAN, audit.FINALIZE_INPUT, audit.HISTORY_INPUT, audit.OPPORTUNITY_INPUT):
        with closing(_connect(path)) as db, db:
            db.execute("BEGIN")
            _, _, registry = _scan(db, expected)
        if as_of_ns < registry.last_clock:
            raise ValueError("model audit memory clock regression")
        if schema == audit.PLAN:
            if as_of_ns != manifest["benchmark"]["declared_freeze_ns"]:
                raise ValueError("model audit registration requires freeze clock")
            head = append(path, expected, manifest)
            return {"schema": "scorpion.model-audit-registration.v1",
                    "authority": "RESEARCH_ONLY", "plan_sha256": stable_hash(manifest),
                    "authorizes_orders": False}, head
        if schema == audit.HISTORY_INPUT:
            _fields(manifest, base | {"claim_sha256"})
            return audit.history(manifest["claim_sha256"], registry.audit_plans,
                                 registry.audit_results, head=expected,
                                    as_of_ns=as_of_ns), expected
        if schema == audit.OPPORTUNITY_INPUT:
            _fields(manifest, base | {"tasks", "declared_budget_microusd"})
            return audit.opportunities(registry.audit_results, manifest["tasks"], head=expected,
                                       as_of_ns=as_of_ns,
                                       budget=manifest["declared_budget_microusd"]), expected
        _fields(manifest, base | {"audit_plan_sha256", "evidence"})
        audit_plan = registry.audit_plans.get(digest(manifest["audit_plan_sha256"]))
        if audit_plan is None:
            raise ValueError("model audit plan not registered")
        audited = audit.resolve(audit_plan, manifest["evidence"], as_of_ns)
        return audited, append(path, expected, audited)
    if schema in (regime.REGISTRATION, regime.FINALIZE_INPUT, regime.HISTORY_INPUT):
        with closing(_connect(path)) as db, db:
            db.execute("BEGIN")
            _, _, registry = _scan(db, expected)
        if as_of_ns < registry.last_clock:
            raise ValueError("regime memory clock regression")
        if schema == regime.HISTORY_INPUT:
            _fields(manifest, base | {"claim_sha256"})
            claim = digest(manifest["claim_sha256"])
            plans = {k: p for k, p in registry.learning_plans.items()
                     if learning_rules.validate_learning_plan(p)[0] == claim}
            return regime.history(claim, plans, registry.regime_results, head=expected,
                                  as_of_ns=as_of_ns), expected
        pin = digest(manifest["learning_plan_sha256"])
        plan = registry.learning_plans.get(pin)
        if plan is None:
            raise ValueError("regime learning plan not registered")
        if schema == regime.REGISTRATION:
            if as_of_ns != plan["benchmark_plan"]["declared_freeze_ns"]:
                raise ValueError("regime registration requires learning freeze clock")
            head = append(path, expected, manifest)
            return {"schema": "scorpion.regime-registration-receipt.v1",
                    "registration_sha256": stable_hash(manifest),
                    "authority": "RESEARCH_ONLY", "authorizes_orders": False}, head
        _fields(manifest, base | {"learning_plan_sha256", "classifications"})
        registration = registry.regime_registrations.get(pin)
        registered_result = registry.learning_results.get(pin)
        if registration is None or registered_result is None:
            raise ValueError("regime finalization requires registered policy and learning result")
        final = regime.finalize(registration, plan, registered_result, manifest["classifications"],
                                as_of_ns=as_of_ns)
        return final, append(path, expected, final)
    if schema == REGISTERED_INPUT:
        _fields(manifest, base | {"learning_plan_sha256", "policy", "policy_pin",
                                  "classifications"})
        pin = digest(manifest["learning_plan_sha256"])
        with closing(_connect(path)) as db, db:
            db.execute("BEGIN")
            _, _, registry = _scan(db, expected)
        plan = registry.learning_plans.get(pin)
        registered_result = registry.learning_results.get(pin)
        if plan is None or registered_result is None or as_of_ns < registry.last_clock:
            raise ValueError("regime qualification requires finalized registered evidence")
        derived = qualify(manifest["policy"], plan["benchmark_plan"], registered_result["evidence"],
                          manifest["classifications"], pin=manifest["policy_pin"],
                          as_of_ns=registered_result["as_of_ns"])
        report = {"schema": "scorpion.registered-regime-qualification.v1",
                  "authority": "RESEARCH_ONLY", "journal_head": expected,
                  "learning_plan_sha256": pin,
                  "learning_result_sha256": registered_result["report_sha256"],
                  "as_of_ns": as_of_ns, "qualification": derived, "authorizes_orders": False,
                  "authorizes_model_promotion": False, "certifies_performance": False}
        return {**report, "report_sha256": stable_hash(report)}, expected
    if schema == "scorpion.learning-claim-status-input.v1":
        _fields(manifest, base | {"proposed"})
        return claim_status(path, expected, manifest["proposed"], as_of_ns=as_of_ns), expected
    if schema == "scorpion.execution-regime-profile-input.v1":
        _fields(manifest, base | {"model_revision_sha256", "account_pin", "data_class"})
        return execution_regime_profile(
            path, expected, model_revision=manifest["model_revision_sha256"],
            account_pin=manifest["account_pin"], data_class=manifest["data_class"],
            as_of_ns=as_of_ns), expected
    if schema == "scorpion.execution-profile-input.v1":
        _fields(manifest, base | {"model_revision_sha256", "account_pin", "data_class"})
        return execution_profile(path, expected, model_revision=manifest["model_revision_sha256"],
                                 account_pin=manifest["account_pin"],
                                 data_class=manifest["data_class"],
                                 as_of_ns=as_of_ns), expected
    if schema == "scorpion.asset-catalog-input.v1":
        _fields(manifest, base)
        return catalog(path, expected, as_of_ns=as_of_ns), expected
    raise ValueError("unknown memory manifest")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--journal", type=Path, required=True)
    p.add_argument("--expected-head", required=True)
    p.add_argument("--manifest", type=Path, required=True)
    p.add_argument("--manifest-sha256", required=True)
    p.add_argument("--as-of-ns", type=int, required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    receipt: dict[str, Any] = {"authorizes_orders": False}
    try:
        if args.out.exists() or args.out.is_symlink():
            raise ValueError("memory output already exists")
        raw = _read(args.manifest, 16 << 20, private=True)
        if hashlib.sha256(raw).hexdigest() != digest(args.manifest_sha256):
            raise ValueError("memory input pin mismatch")
        result, head = run(args.journal, args.expected_head, _object(raw), as_of_ns=args.as_of_ns)
        receipt.update(head=head, result_sha256=stable_hash(result))
        try:
            publish_private_artifact(args.out, canonical_json(result).encode(), limit=16 << 20)
        except Exception:
            print(canonical_json({**receipt, "status": "PUBLICATION_FAILED"}))
            return 1
        print(canonical_json({**receipt, "status": "MEMORY_COMPLETE"}))
        return 0
    except Exception:
        print('{"status":"MEMORY_REFUSED","authorizes_orders":false}')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
