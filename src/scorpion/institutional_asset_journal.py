"""Private persistent DNA archive and one-shot benchmark campaign admission.

CAS hash-linked entries, external head required, journal-wide declared
identity/interval reuse rejection. Registration order is durable but is not
an external trusted timestamp or proof of source identity/independence.
"""
from __future__ import annotations

import os
import sqlite3
import stat
from bisect import bisect_left
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from typing import Any

from . import institutional_broker_authority as broker_authority
from . import institutional_capital_qualification as capital
from . import institutional_decay_atlas as decay
from . import institutional_ensemble as ensemble
from . import institutional_execution_memory as execution_memory
from . import institutional_execution_regret as regret
from . import institutional_execution_transfer as transfer
from . import institutional_integrity as integrity
from . import institutional_learning_rules as learning_rules
from . import institutional_margin_calibration as margin_calibration
from . import institutional_model_audit as audit
from . import institutional_regime_qualification as regime
from . import institutional_research_portfolio as portfolio
from . import institutional_transfer_passport as passport
from . import screenshot_replay as screen_replay
from . import screenshot_shadow_campaign as screen_shadow
from . import screenshot_trade_intelligence as screenshot
from .execution_meta_labels import _fields, _unique_json
from .institutional_benchmark import PLAN_SCHEMA, REPORT_SCHEMA, validate_plan, verify_result
from .institutional_evidence_atlas import HORIZONS
from .institutional_filings import MAX_NS
from .institutional_flow import symbol
from .market_asset_memory import GENESIS, MAX_BYTES, MAX_REPORT_BYTES, _connect
from .market_intelligence_assets import digest, integer, opaque
from .provenance import canonical_json, stable_hash

MAX_ENTRIES = 512


def initialize(path: Path) -> None:
    info = path.parent.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077):
        raise ValueError("private journal directory required")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    with closing(_connect(path)) as db, db:
        db.execute("CREATE TABLE assets (seq INTEGER PRIMARY KEY, parent TEXT NOT NULL, "
                   "head TEXT UNIQUE NOT NULL, payload BLOB NOT NULL)")


class Registry:
    def __init__(self) -> None:
        self.portfolio = portfolio.Portfolio()
        self.screenshot_replay_policy: dict[str, Any] | None = None
        self.screenshot_replay_results: dict[str, dict[str, Any]] = {}
        self.screenshot_shadow_policy: dict[str, Any] | None = None
        self.screenshot_shadow_bookings: dict[str, dict[str, Any]] = {}
        self.screenshot_policy: dict[str, Any] | None = None
        self.screenshot_results: dict[str, dict[str, Any]] = {}
        self.screenshot_images: set[str] = set()
        self.screenshot_messages: set[str] = set()
        self.screenshot_quotes: set[str] = set()
        self.screenshot_contracts: dict[str, int] = {}
        self.margin_predictions: dict[str, dict[str, Any]] = {}
        self.broker_evidence_positions: dict[str, dict[str, Any]] = {}
        self.broker_challenges: dict[str, dict[str, Any]] = {}
        self.broker_evidence: dict[str, dict[str, Any]] = {}
        self.broker_nonces: set[str] = set()
        self.broker_snapshot_sources: set[str] = set()
        self.contamination_policy: dict[str, Any] | None = None
        self.contamination_incidents: dict[str, dict[str, Any]] = {}
        self.identities: set[str] = set()
        self.sources: set[str] = set()
        self.intervals: dict[tuple[str, str], list[tuple[int, int]]] = defaultdict(list)
        self.plans: dict[str, tuple[str, int, int]] = {}
        self.results: set[str] = set()
        self.windows = 0
        self.last_clock = 0
        self.learning_plans: dict[str, dict[str, Any]] = {}
        self.learning_results: dict[str, dict[str, Any]] = {}
        self.claim_latest: dict[str, str] = {}
        self.claim_rules: dict[str, str] = {}
        self.learning_campaigns: set[str] = set()
        self._resolving_learning = False
        self.regime_registrations: dict[str, dict[str, Any]] = {}
        self.regime_results: dict[str, dict[str, Any]] = {}
        self.regime_rules: dict[str, str] = {}
        self.audit_plans: dict[str, dict[str, Any]] = {}
        self.audit_results: dict[str, dict[str, Any]] = {}
        self.audit_campaigns: set[str] = set()
        self.audit_claims: dict[str, tuple[int, set[str]]] = {}
        self._resolving_audit = False
        self.ensemble_plans: dict[str, dict[str, Any]] = {}
        self.ensemble_results: dict[str, dict[str, Any]] = {}
        self.ensemble_campaigns: set[str] = set()
        self.ensemble_groups: dict[str, set[str]] = {}
        self.ensemble_latest: dict[str, str] = {}
        self._resolving_ensemble = False
        self.decay_policies: dict[str, dict[str, Any]] = {}
        self.decay_claim_windows: dict[str, tuple[int, int]] = {}
        self.execution_plans: dict[str, dict[str, Any]] = {}
        self.execution_results: dict[str, dict[str, Any]] = {}
        self.execution_entries: dict[str, dict[str, Any]] = {}
        self.regret_plans: dict[str, dict[str, Any]] = {}
        self.regret_results: dict[str, dict[str, Any]] = {}
        self.regret_parent_pins: set[str] = set()
        self.regret_entries: dict[str, dict[str, Any]] = {}
        self.capital_policies: dict[str, dict[str, Any]] = {}
        self.capital_results: dict[str, dict[str, Any]] = {}
        self.capital_witnesses: dict[tuple[str, str], dict[str, Any]] = {}
        self.capital_parent_pins: set[str] = set()
        self.transfer_plans: dict[str, dict[str, Any]] = {}
        self.transfer_results: dict[str, dict[str, Any]] = {}
        self.transfer_targets: set[str] = set()
        self.passport_policies: dict[str, dict[str, Any]] = {}
        self.passport_entries: dict[str, dict[str, Any]] = {}
        self.passport_transfer_pins: set[str] = set()
        self.execution_clients: set[str] = set()
        self.execution_brokers: set[str] = set()
        self.execution_sources: set[str] = set()
        self.execution_campaigns: set[str] = set()

    def _reserve(self, identity: str, source: str, instrument: str, group: str,
                 start: int, end: int) -> None:
        opaque(identity)
        digest(source)
        symbol(instrument)
        opaque(group)
        integer(start, 1, MAX_NS)
        integer(end, start, MAX_NS)
        if identity in self.identities or source in self.sources:
            raise ValueError("declared evidence already reserved")
        # Compare both instrument and group. This is strict single-use within
        # the journal, not a guarantee against aliasing or another database.
        keys = (("instrument", instrument), ("group", group))
        for key in keys:
            previous = self.intervals[key]
            pos = bisect_left(previous, (start, end))
            if ((pos and previous[pos-1][1] >= start)
                    or (pos < len(previous) and previous[pos][0] <= end)):
                raise ValueError("overlapping evidence interval")
        for key in keys:
            previous = self.intervals[key]
            previous.insert(bisect_left(previous, (start, end)), (start, end))
        self.identities.add(identity)
        self.sources.add(source)

    def consume(self, payload: dict[str, Any]) -> None:
        schema = payload.get("schema")
        if schema == margin_calibration.PLAN:
            clock = margin_calibration.register(payload, self)
            self.margin_predictions[payload["challenge_sha256"]] = payload
        elif schema == screen_replay.POLICY:
            clock = screen_replay.register(payload, self)
            self.screenshot_replay_policy = payload
        elif schema == screen_replay.OUTCOME:
            replay_result = screen_replay.evaluate(payload, self)
            clock = replay_result["as_of_ns"]
            self.screenshot_replay_results[replay_result["evidence_sha256"]] = replay_result
        elif schema == screen_shadow.AUTO:
            shadow_result = screen_shadow.auto(payload, self)
            clock = shadow_result["as_of_ns"]
        elif schema == screen_shadow.POLICY:
            clock = screen_shadow.register(payload, self)
            self.screenshot_shadow_policy = payload
        elif schema == screen_shadow.BOOK:
            shadow_result = screen_shadow.book(payload, self)
            clock = shadow_result["as_of_ns"]
            self.screenshot_shadow_bookings[shadow_result["evidence_sha256"]] = shadow_result
        elif schema == screenshot.POLICY:
            if self.screenshot_policy is not None:
                raise ValueError("screenshot policy immutable")
            clock = screenshot.validate_policy(payload)
            self.screenshot_policy = payload
        elif schema == screenshot.ENTRY:
            if self.screenshot_policy is None:
                raise ValueError("screenshot policy not registered")
            report = screenshot.evaluate(self.screenshot_policy, payload)
            clock = report["as_of_ns"]
            image = report["image_sha256"]
            message = report["message_id"]
            quote = report["quote_id_sha256"]
            if (image in self.screenshot_images or message in self.screenshot_messages
                    or quote in self.screenshot_quotes):
                raise ValueError("screenshot image, message or quote already consumed")
            isolated = integrity.blocked(self)
            if any(report[k] in isolated for k in ("image_sha256", "source_sha256",
                                                   "recognition_sha256", "quote_id_sha256")):
                raise ValueError("screenshot evidence quarantined")
            contract = report["contract_key"]
            if report["candidate"] is not None:
                prior = self.screenshot_contracts.get(contract)
                if prior is not None and clock-prior < self.screenshot_policy["repeat_cooldown_ns"]:
                    raise ValueError("screenshot semantic repeat cooldown")
                self.screenshot_contracts[contract] = clock
            self.screenshot_images.add(image)
            self.screenshot_messages.add(message)
            if quote is not None:
                self.screenshot_quotes.add(quote)
            self.screenshot_results[report["report_sha256"]] = report
        elif schema == broker_authority.CHALLENGE:
            _fields(payload, {"schema", "authority", "challenge"})
            challenge = payload["challenge"]
            clock = broker_authority.validate_challenge(challenge)
            nonce = challenge["nonce_sha256"]
            if payload["authority"] != "RESEARCH_ONLY" or nonce in self.broker_nonces:
                raise ValueError("broker challenge authority or nonce reuse")
            self.broker_nonces.add(nonce)
            self.broker_challenges[stable_hash(challenge)] = challenge
        elif schema == broker_authority.ENTRY:
            _fields(payload, {"schema", "authority", "manifest", "as_of_ns"})
            manifest = payload["manifest"]
            pin = digest(manifest["challenge_pin"])
            challenge = self.broker_challenges.get(pin)
            if (payload["authority"] != "RESEARCH_ONLY" or challenge is None
                    or challenge != manifest["challenge"] or pin in self.broker_evidence):
                raise ValueError("broker challenge unregistered or consumed")
            clock = integer(payload["as_of_ns"], self.last_clock, MAX_NS)
            report = broker_authority.evaluate(manifest, head=challenge["journal_head"],
                                               as_of_ns=clock)
            sources = {manifest["solvency"][k]["payload"]["source_sha256"]
                       for k in ("broker_snapshot", "ledger_snapshot")}
            if len(sources) != 2 or sources & self.broker_snapshot_sources:
                raise ValueError("broker source reuse")
            self.broker_snapshot_sources |= sources
            self.broker_evidence[pin] = broker_authority.admitted(report)
            self.broker_evidence_positions[pin] = manifest["solvency"]["broker_snapshot"]["payload"]
        elif schema == integrity.POLICY:
            if self.contamination_policy is not None:
                raise ValueError("quarantine policy immutable")
            clock = integrity.register(payload)
            self.contamination_policy = payload
        elif schema == integrity.INCIDENT:
            clock = integrity.verify(payload, self)
            self.contamination_incidents[payload["receipt"]["case_sha256"]] = payload
        elif schema == portfolio.POLICY:
            clock = self.portfolio.register(payload)
        elif schema == portfolio.RESERVE:
            clock = self.portfolio.reserve(payload, self.learning_plans, self.learning_results)
            self.consume(payload["learning_plan"])
        elif schema == portfolio.SETTLE:
            clock = self.portfolio.settle(payload, self.learning_results)
        elif schema == learning_rules.PLAN:
            claim, benchmark = learning_rules.validate_learning_plan(payload)
            clock = benchmark["declared_freeze_ns"]
            pin = stable_hash(payload)
            rules = learning_rules.rules_digest(payload)
            if pin in self.learning_plans:
                raise ValueError("learning plan already registered")
            if self.claim_rules.get(claim, rules) != rules:
                raise ValueError("learning claim rules cannot drift")
            latest = self.claim_latest.get(claim)
            if latest is not None:
                result = self.learning_results.get(latest)
                if result is None:
                    raise ValueError("learning claim already active")
                if clock < result["as_of_ns"]+payload["cooldown_ns"]:
                    raise ValueError("learning claim cooldown")
            # Reuse the existing benchmark registry for leakage checks. This
            # deliberately excludes using the exact same evidence twice.
            self.consume(benchmark)
            self.claim_latest[claim] = pin
            self.claim_rules[claim] = rules
            self.learning_plans[pin] = payload
            self.learning_campaigns.add(benchmark["campaign"])
        elif schema == learning_rules.RESULT:
            pin = digest(payload["learning_plan_sha256"])
            learning_plan = self.learning_plans.get(pin)
            if learning_plan is None or pin in self.learning_results:
                raise ValueError("unregistered or finalized learning plan")
            learning_rules.recheck(payload, learning_plan)
            clock = payload["as_of_ns"]
            self._resolving_learning = True
            try:
                self.consume(payload["benchmark"])
            finally:
                self._resolving_learning = False
            self.learning_results[pin] = payload
        elif schema == audit.PLAN:
            claim, audit_cases, _ = audit.validate(payload)
            benchmark = payload["benchmark"]
            clock = benchmark["declared_freeze_ns"]
            pin = stable_hash(payload)
            prior_end, prior_groups = self.audit_claims.get(claim, (0, set()))
            groups = {c.leakage_group for c in audit_cases}
            if (pin in self.audit_plans or groups & prior_groups
                    or min(c.feature_start_ns for c in audit_cases)
                    <= prior_end+benchmark["embargo_ns"]):
                raise ValueError("model audit claim evidence overlap or reuse")
            self.consume(benchmark)
            self.audit_plans[pin] = payload
            self.audit_campaigns.add(benchmark["campaign"])
            self.audit_claims[claim] = (max(c.label_event_ns for c in audit_cases)
                                        +benchmark["embargo_ns"], prior_groups | groups)
        elif schema == audit.RESULT:
            pin = digest(payload["audit_plan_sha256"])
            audit_plan = self.audit_plans.get(pin)
            if audit_plan is None or pin in self.audit_results:
                raise ValueError("unregistered or finalized model audit")
            audit.recheck(payload, audit_plan)
            clock = payload["as_of_ns"]
            self._resolving_audit = True
            try:
                self.consume(payload["benchmark"])
            finally:
                self._resolving_audit = False
            self.audit_results[pin] = payload
        elif schema == decay.POLICY:
            claim, clock, monitor_end = decay.register(payload, self.ensemble_plans,
                                                        self.ensemble_results)
            previous_window = self.decay_claim_windows.get(claim)
            if previous_window is not None and clock < previous_window[1]:
                raise ValueError("decay surveillance already active")
            pin = stable_hash(payload)
            if pin in self.decay_policies:
                raise ValueError("decay policy already registered")
            self.decay_claim_windows[claim] = (clock, monitor_end)
            self.decay_policies[pin] = payload
        elif schema == ensemble.PLAN:
            claim, ensemble_cases, _ = ensemble.validate(payload)
            benchmark = payload["benchmark"]
            clock = benchmark["declared_freeze_ns"]
            pin = stable_hash(payload)
            latest_window = self.decay_claim_windows.get(claim)
            if latest_window is not None and clock <= latest_window[0]:
                raise ValueError("ensemble freeze must follow decay policy")
            groups = {c.leakage_group for c in ensemble_cases}
            previous_groups = self.ensemble_groups.get(claim, set())
            if pin in self.ensemble_plans or groups & previous_groups:
                raise ValueError("ensemble claim evidence reuse")
            latest_ensemble = self.ensemble_latest.get(claim)
            if latest_ensemble is not None:
                ensemble_previous = self.ensemble_results.get(latest_ensemble)
                if ensemble_previous is None or clock <= ensemble_previous["as_of_ns"]:
                    raise ValueError("ensemble prior campaign unresolved or freeze not fresh")
            if ensemble.parent_flags(payload, self.audit_plans, self.audit_results, as_of_ns=clock):
                raise ValueError("ensemble parent audit absent, stale, unresolved or superseded")
            self.consume(benchmark)
            self.ensemble_plans[pin] = payload
            self.ensemble_campaigns.add(benchmark["campaign"])
            self.ensemble_groups[claim] = previous_groups | groups
            self.ensemble_latest[claim] = pin
        elif schema == ensemble.RESULT:
            pin = digest(payload["ensemble_plan_sha256"])
            ensemble_plan = self.ensemble_plans.get(pin)
            if ensemble_plan is None or pin in self.ensemble_results:
                raise ValueError("unregistered or finalized ensemble")
            ensemble.recheck(payload, ensemble_plan)
            clock = payload["as_of_ns"]
            self._resolving_ensemble = True
            try:
                self.consume(payload["benchmark"])
            finally:
                self._resolving_ensemble = False
            self.ensemble_results[pin] = payload
        elif schema == regime.REGISTRATION:
            pin = digest(payload["learning_plan_sha256"])
            learning_plan = self.learning_plans.get(pin)
            if (learning_plan is None or pin in self.learning_results
                    or pin in self.regime_registrations):
                raise ValueError("regime registration must precede learning finalization")
            rules = regime.register_policy(payload, learning_plan)
            claim, benchmark = learning_rules.validate_learning_plan(learning_plan)
            if self.regime_rules.get(claim, rules) != rules:
                raise ValueError("regime qualification rules cannot drift")
            self.regime_rules[claim] = rules
            self.regime_registrations[pin] = payload
            clock = benchmark["declared_freeze_ns"]
        elif schema == regime.FINALIZATION:
            pin = digest(payload["learning_plan_sha256"])
            registration = self.regime_registrations.get(pin)
            learning_plan = self.learning_plans.get(pin)
            result = self.learning_results.get(pin)
            if (registration is None or learning_plan is None or result is None
                    or pin in self.regime_results):
                raise ValueError("unregistered or finalized regime campaign")
            clock = payload["as_of_ns"]
            recomputed = regime.finalize(registration, learning_plan, result,
                                         payload["classifications"], as_of_ns=clock)
            if canonical_json(recomputed) != canonical_json(payload):
                raise ValueError("regime result differs from recomputed evidence")
            for row in payload["classifications"]:
                source = digest(row["payload"]["source_sha256"])
                if source in self.sources:
                    raise ValueError("regime source reused across journal")
                self.sources.add(source)
            self.regime_results[pin] = payload
        elif schema == execution_memory.PLAN:
            plan, scenarios = execution_memory.validate_plan(payload)
            clock = plan["frozen_ns"]
            pin = stable_hash(payload)
            if pin in self.execution_plans or plan["campaign"] in self.execution_campaigns:
                raise ValueError("execution memory campaign reused")
            for row in plan["cases"]:
                client = row["client_order_sha256"]
                if client in self.execution_clients:
                    raise ValueError("execution memory client reused")
                self.execution_clients.add(client)
                scenario = scenarios[row["scenario"]["identity"]]
                # Restrict repeated windows even across DS classes. No
                # double counting of capture or benchmark evidence.
                self._reserve(scenario.identity, stable_hash(("twin-case", client)),
                              scenario.instrument, plan["campaign"], scenario.decision_ns,
                              scenario.decision_ns+scenario.delay_ns+scenario.wait_ns)
            self.execution_plans[pin] = payload
            self.execution_campaigns.add(plan["campaign"])
        elif schema == execution_memory.RESULT:
            pin = digest(payload["memory_plan_sha256"])
            execution_plan = self.execution_plans.get(pin)
            if execution_plan is None or pin in self.execution_results:
                raise ValueError("unregistered or finalized execution memory plan")
            report, brokers, sources = execution_memory.verify_result(payload, execution_plan)
            if brokers & self.execution_brokers or sources & (self.execution_sources | self.sources):
                raise ValueError("execution memory observation reused")
            self.execution_brokers.update(brokers)
            self.execution_sources.update(sources)
            self.sources.update(sources)
            self.execution_results[pin] = report
            self.execution_entries[pin] = payload
            clock = payload["archive_review"]["reviewed_ns"]
        elif schema == regret.PLAN:
            parent_pin = digest(payload["memory_plan_sha256"])
            parent_plan = self.execution_plans.get(parent_pin)
            if (parent_plan is None or parent_pin in self.execution_entries
                    or parent_pin in self.regret_parent_pins):
                raise ValueError("regret requires one pre-observation registered parent")
            regret.validate(payload, parent_plan)
            clock = payload["frozen_ns"]
            self.regret_plans[stable_hash(payload)] = payload
            self.regret_parent_pins.add(parent_pin)
        elif schema == regret.RESULT:
            pin = digest(payload["regret_plan_sha256"])
            regret_plan = self.regret_plans.get(pin)
            if regret_plan is None or pin in self.regret_results:
                raise ValueError("regret unregistered or finalized plan")
            parent_pin = regret_plan["memory_plan_sha256"]
            parent_entry = self.execution_entries.get(parent_pin)
            if parent_entry is None:
                raise ValueError("regret requires finalized execution memory")
            self.regret_results[pin] = regret.verify(
                payload, regret_plan, self.execution_plans[parent_pin], parent_entry)
            self.regret_entries[pin] = payload
            clock = payload["review"]["reviewed_ns"]
        elif schema == capital.POLICY:
            clock, parent_pins = capital.register(payload, self)
            pin = stable_hash(payload)
            if pin in self.capital_policies:
                raise ValueError("capital policy already registered")
            self.capital_policies[pin] = payload
            self.capital_parent_pins.update(parent_pins)
        elif schema == capital.REPLAY:
            policy_pin, replay_pin, clock = capital.verify_witness(payload, self)
            self.capital_witnesses[(policy_pin, replay_pin)] = payload
        elif schema == capital.RESULT:
            policy_pin = digest(payload["policy_sha256"])
            capital_policy = self.capital_policies.get(policy_pin)
            if capital_policy is None or policy_pin in self.capital_results:
                raise ValueError("capital policy unregistered or finalized")
            clock = payload["as_of_ns"]
            if canonical_json(capital.assess(capital_policy, self, as_of_ns=clock)) != canonical_json(
                    payload):
                raise ValueError("capital result replay differs")
            self.capital_results[policy_pin] = payload
        elif schema == transfer.PLAN:
            clock, target = transfer.register(payload, self)
            pin = stable_hash(payload)
            self.transfer_plans[pin] = payload
            self.transfer_targets.add(target)
        elif schema == transfer.RESULT:
            pin = digest(payload["plan_sha256"])
            transfer_plan = self.transfer_plans.get(pin)
            if transfer_plan is None or pin in self.transfer_results:
                raise ValueError("transfer plan unregistered or finalized")
            clock = payload["as_of_ns"]
            if canonical_json(transfer.assess(transfer_plan, self, as_of_ns=clock)) != canonical_json(
                    payload):
                raise ValueError("transfer result replay differs")
            self.transfer_results[pin] = payload
        elif schema == passport.POLICY:
            clock, transfer_pin = passport.register(payload, self)
            if transfer_pin in integrity.blocked(self):
                raise ValueError("quarantined transfer evidence")
            self.passport_policies[stable_hash(payload)] = payload
            self.passport_transfer_pins.add(transfer_pin)
        elif schema == passport.ENTRY:
            passport_pin, clock = passport.verify_entry(payload, self)
            if passport_pin in integrity.blocked(self):
                raise ValueError("quarantined passport evidence")
            self.passport_entries[passport_pin] = payload
        elif schema == PLAN_SCHEMA:
            cases, _ = validate_plan(payload)
            campaign = payload["campaign"]
            clock = payload["declared_freeze_ns"]
            if campaign in self.plans:
                raise ValueError("campaign already registered")
            for case in cases:
                self._reserve(case.identity, stable_hash(("benchmark-case", campaign, case.identity)),
                              case.instrument,
                              case.leakage_group, case.feature_start_ns,
                              case.label_event_ns+payload["embargo_ns"])
            self.plans[campaign] = (stable_hash(payload), len(cases),
                                    max(c.label_event_ns for c in cases))
        elif schema == REPORT_SCHEMA:
            verify_result(payload)
            campaign = payload["campaign"]
            if campaign in self.ensemble_campaigns and not self._resolving_ensemble:
                raise ValueError("ensemble campaign must finalize through wrapper")
            if campaign in self.audit_campaigns and not self._resolving_audit:
                raise ValueError("model audit campaign must finalize through wrapper")
            if campaign in self.learning_campaigns and not self._resolving_learning:
                raise ValueError("learning campaign must finalize through wrapper")
            clock = payload["as_of_ns"]
            registered_plan = self.plans.get(campaign)
            if (registered_plan is None or registered_plan[0] != payload["plan_sha256"]
                    or registered_plan[1] != payload["case_count"]
                    or registered_plan[2] > clock or campaign in self.results):
                raise ValueError("unregistered, changed, or already evaluated campaign")
            # Even incomplete results consume the campaign to prevent iterative
            # evaluation on the same holdout.
            for source in (*payload["feature_sources"], *payload["outcome_sources"]):
                if source in self.sources:
                    raise ValueError("outcome evidence reused")
                self.sources.add(source)
            self.results.add(campaign)
        elif schema == "scorpion.capture-atlas-derivation.v1":
            _fields(payload, {"schema", "authority", "as_of_ns", "capture_head", "policy_sha256",
                              "capture_report_sha256", "recipe_sha256", "availability", "atlas",
                              "vendor_authenticity_verified", "authorizes_orders",
                              "authorizes_model_promotion", "authorizes_redistribution",
                              "report_sha256"})
            if (payload["authority"] != "RESEARCH_ONLY"
                    or payload["availability"] != "MAX_DECLARED_RECEIPT_AND_REVIEW"
                    or any(payload[k] is not False for k in ("vendor_authenticity_verified",
                        "authorizes_orders", "authorizes_model_promotion",
                        "authorizes_redistribution"))
                    or stable_hash({k: v for k, v in payload.items() if k != "report_sha256"})
                    != digest(payload["report_sha256"])):
                raise ValueError("capture atlas derivation integrity")
            for key in ("capture_head", "policy_sha256", "capture_report_sha256", "recipe_sha256"):
                digest(payload[key])
            inner = payload["atlas"]
            clock = integer(payload["as_of_ns"], 1, MAX_NS)
            if (inner.get("schema") != "scorpion.institutional-evidence-atlas.v1"
                    or inner.get("as_of_ns") != clock
                    or inner.get("data_class") not in ("SYNTHETIC", "DECLARED_HISTORICAL")):
                raise ValueError("capture atlas derivation scope")
            self.consume(inner)
        elif schema == "scorpion.institutional-evidence-atlas.v1":
            if payload.get("authority") != "RESEARCH_ONLY" or any(
                payload.get(k) is not False for k in (
                "causal_impact_verified", "source_authenticity_verified", "coverage_complete",
                "authorizes_orders", "certifies_performance", "authorizes_model_promotion",
            )):
                raise ValueError("atlas authority")
            if stable_hash({k: v for k, v in payload.items() if k != "report_sha256"}) != digest(
                payload.get("report_sha256")
            ):
                raise ValueError("atlas report integrity")
            clock = integer(payload["as_of_ns"], 1, MAX_NS)
            windows = payload["windows"]
            if not isinstance(windows, list) or not 1 <= len(windows) <= 2048:
                raise ValueError("atlas roster")
            for row in windows:
                _fields(row, {"window", "instrument", "leakage_group", "start_ns", "end_ns",
                              "outcome_end_ns", "source_sha256", "fingerprint", "estimated_direction",
                              "within_window_midpoint_change_bps", "observed_markouts"})
                end = integer(row["end_ns"], row["start_ns"]+1, clock)
                if row["outcome_end_ns"] != end+max(HORIZONS) or row["outcome_end_ns"] > clock:
                    raise ValueError("atlas horizon incomplete")
                self._reserve(row["window"], row["source_sha256"], row["instrument"],
                              row["leakage_group"], row["start_ns"], row["outcome_end_ns"])
                self.windows += 1
        else:
            raise ValueError("asset schema")
        if clock < self.last_clock:
            raise ValueError("declared journal clock regression")
        self.last_clock = clock


def _link(seq: int, previous: str, payload: dict[str, Any]) -> str:
    return stable_hash(("scorpion.institutional-asset-journal.v1", seq, previous, payload))


def _scan(db: sqlite3.Connection, expected: str) -> tuple[int, int, Registry]:
    digest(expected)
    count, size, largest = db.execute(
        "SELECT COUNT(*), COALESCE(SUM(length(payload)),0), "
        "COALESCE(MAX(length(payload)),0) FROM assets"
    ).fetchone()
    if count > MAX_ENTRIES or size > MAX_BYTES or largest > MAX_REPORT_BYTES:
        raise ValueError("asset storage bound")
    registry = Registry()
    previous = GENESIS
    for index, (seq, parent, head, raw) in enumerate(db.execute(
        "SELECT seq,parent,head,payload FROM assets ORDER BY seq"
    ), 1):
        payload = _unique_json(raw)
        if (seq != index or parent != previous or _link(seq, parent, payload) != head
                or canonical_json(payload).encode() != raw):
            raise ValueError("asset journal link integrity")
        if payload.get("schema") == broker_authority.CHALLENGE:
            challenge = payload.get("challenge")
            if not isinstance(challenge, dict) or challenge.get("journal_head") != previous:
                raise ValueError("broker challenge prior head mismatch")
        registry.consume(payload)
        previous = head
    if expected != previous:
        raise ValueError("expected head mismatch")
    return count, size, registry


def append(path: Path, expected: str, payload: dict[str, Any]) -> str:
    """Trusted caller only; CLI recomputes reports from pinned source inputs."""
    raw = canonical_json(payload).encode()
    if len(raw) > MAX_REPORT_BYTES:
        raise ValueError("asset payload bound")
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        count, size, registry = _scan(db, expected)
        if count >= MAX_ENTRIES or size+len(raw) > MAX_BYTES:
            raise ValueError("journal storage bound")
        # Normalize to the same representation that is validated during replay.
        if (payload.get("schema") == broker_authority.CHALLENGE
                and payload["challenge"]["journal_head"] != expected):
            raise ValueError("broker challenge prior head mismatch")
        registry.consume(_unique_json(raw))
        head = _link(count+1, expected, payload)
        db.execute("INSERT INTO assets VALUES (?,?,?,?)", (count+1, expected, head, raw))
    return head


def verify(path: Path, expected: str) -> dict[str, Any]:
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN")
        count, size, registry = _scan(db, expected)
    return {"head": expected, "entries": count, "canonical_bytes": size,
            "dna_windows": registry.windows, "registered_campaigns": len(registry.plans),
            "evaluated_campaigns": len(registry.results), "reserved_sources": len(registry.sources),
            "learning_claims": len(registry.claim_latest),
            "learning_results": len(registry.learning_results),
            "execution_memory_campaigns": len(registry.execution_plans),
            "execution_memory_results": len(registry.execution_results),
            "execution_regret_campaigns": len(registry.regret_plans),
            "execution_regret_results": len(registry.regret_results),
            "capital_policies": len(registry.capital_policies),
            "capital_replay_witnesses": len(registry.capital_witnesses),
            "capital_results": len(registry.capital_results),
            "transfer_plans": len(registry.transfer_plans),
            "transfer_results": len(registry.transfer_results),
            "passport_policies": len(registry.passport_policies),
            "passport_entries": len(registry.passport_entries),
            "broker_challenges": len(registry.broker_challenges),
            "broker_evidence": len(registry.broker_evidence),
            "contamination_incidents": len(registry.contamination_incidents),
            "screenshot_evidence": len(registry.screenshot_results),
            "source_authenticity_verified": False, "authorizes_orders": False}


def export(path: Path, expected: str, sequence: int) -> dict[str, Any]:
    """Recover a committed private payload even after atomic publication fails."""
    integer(sequence, 1, MAX_ENTRIES)
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN")
        count, _, _ = _scan(db, expected)
        if sequence > count:
            raise ValueError("unknown asset sequence")
        raw = db.execute("SELECT payload FROM assets WHERE seq=?", (sequence,)).fetchone()[0]
        payload: dict[str, Any] = _unique_json(raw)
    return payload


def neighbors(path: Path, expected: str, query: dict[str, Any], *,
              window: str, top_k: int) -> dict[str, Any]:
    """Fixed anonymous DNA distance over prior elapsed same-instrument windows.

    References must have been archived by their declared report clock before
    the query feature window begins. No outcome information used for ranking.
    """
    from fractions import Fraction

    integer(top_k, 1, 50)
    opaque(window)
    if query.get("schema") != "scorpion.institutional-evidence-atlas.v1":
        raise ValueError("atlas query required")
    Registry().consume(query)
    targets = [r for r in query["windows"] if r["window"] == window]
    if len(targets) != 1:
        raise ValueError("target window not found")
    target = targets[0]

    def vector(row: dict[str, Any]) -> tuple[Fraction, ...] | None:
        values = []
        for key in ("classified_share", "off_exchange_share", "estimated_signed_share"):
            val = row["fingerprint"].get(key)
            if val is None:
                return None
            n = integer(val["numerator"], -10**18, 10**18)
            d = integer(val["denominator"], 1, 10**18)
            ratio = Fraction(n, d)
            if not (-1 if key == "estimated_signed_share" else 0) <= ratio <= 1:
                raise ValueError("invalid DNA ratio")
            values.append(ratio)
        return tuple(values)

    target_vector = vector(target)
    matches: list[tuple[Fraction, str, dict[str, Any]]] = []
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN")
        _scan(db, expected)
        if target_vector is not None:
            for (raw,) in db.execute("SELECT payload FROM assets ORDER BY seq"):
                report: dict[str, Any] = _unique_json(raw)
                if report.get("schema") == "scorpion.capture-atlas-derivation.v1":
                    report = report["atlas"]
                if (report.get("schema") != query["schema"]
                        or report.get("data_class") != query.get("data_class")
                        or report["as_of_ns"] >= target["start_ns"]):
                    continue
                for row in report["windows"]:
                    if (row["instrument"] != target["instrument"]
                            or row["leakage_group"] == target["leakage_group"]
                            or row["outcome_end_ns"] >= target["start_ns"]
                            or row["source_sha256"] == target["source_sha256"]):
                        continue
                    ref = vector(row)
                    if ref is None:
                        continue
                    distance = sum((abs(a-b) for a, b in zip(target_vector, ref, strict=True)),
                                   Fraction())
                    matches.append((distance, row["window"], row))
    ranked = []
    for distance, identity, row in sorted(matches, key=lambda item: (item[0], item[1]))[:top_k]:
        ranked.append({"window": identity, "distance": {"numerator": distance.numerator,
                                                       "denominator": distance.denominator},
                       "prior_markouts": row["observed_markouts"]})
    return {"schema": "scorpion.institutional-dna-neighbors.v1", "authority": "RESEARCH_ONLY",
            "journal_head": expected, "target_window": window, "target_vector_available": (
                target_vector is not None), "candidates": len(matches), "nearest": ranked,
            "source_authenticity_verified": False, "predictive_value_verified": False,
            "authorizes_orders": False}
