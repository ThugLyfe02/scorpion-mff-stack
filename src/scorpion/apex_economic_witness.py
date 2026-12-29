"""Frozen walk-forward economic diagnostics and additional PAPER review veto.

Observed residuals are not probabilistic confidence bounds; no trading authority.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from .apex_attestation import MAX_MS, Claim, TrustKey, digest, distinct_keys, verify
from .apex_decision_accountability import READY, _validate_verdict
from .apex_entry_verdict import Verdict
from .apex_futures import TICK_CENTS, integer
from .apex_native import NS
from .apex_opportunity_admission import Admission
from .apex_opportunity_tournament import Protocol, Report
from .apex_paper_lifecycle import Campaign
from .apex_review_coordinator import Dossier
from .apex_transfer import Rational
from .provenance import stable_hash


def model_pin(p: Protocol) -> str:
    """Pin economic execution assumptions, including the scenario cost grid."""
    return stable_hash((p.native, p.delays_ms, p.horizon_ms, p.stress_ticks,
                        p.extra_fee_cents, p.shocks, p.risk_friction_ticks,
                        p.max_stress_cents, p.max_gross_micro, p.hurdle_cents,
                        p.clip_cents, p.max_input_age_ms, p.forecaster_key))


@dataclass(frozen=True, slots=True)
class Fold:
    campaign_sha256: str
    protocol_sha256: str
    phase: str

    def __post_init__(self) -> None:
        digest(self.campaign_sha256)
        digest(self.protocol_sha256)
        if self.phase not in ("TRAIN", "HOLDOUT"):
            raise ValueError("fold phase")


@dataclass(frozen=True, slots=True)
class Policy:
    strategy_sha256: str
    seal_sha256: str
    model_sha256: str
    folds: tuple[Fold, ...]
    min_train: int
    min_holdout: int
    min_campaigns_per_phase: int
    minimum_leave_one_campaign_out_cents: int
    max_holdout_miss_bps: int
    max_history_age_ms: int
    max_estimate_age_ms: int
    min_adjusted_score_cents: int

    def __post_init__(self) -> None:
        for h in (self.strategy_sha256, self.seal_sha256, self.model_sha256):
            digest(h)
        if (not 4 <= len(self.folds) <= 8
                or len({f.campaign_sha256 for f in self.folds}) != len(self.folds)
                or tuple(f.phase for f in self.folds) !=
                tuple(sorted((f.phase for f in self.folds), reverse=True))):
            raise ValueError("frozen fold roster")
        integer(self.min_campaigns_per_phase, 2, 4)
        for phase in ("TRAIN", "HOLDOUT"):
            if sum(f.phase == phase for f in self.folds) < self.min_campaigns_per_phase:
                raise ValueError("fold campaign floor")
        integer(self.min_train, 2, 256)
        integer(self.min_holdout, 2, 256)
        integer(self.minimum_leave_one_campaign_out_cents, 1, 10**9)
        integer(self.max_holdout_miss_bps, 0, 10000)
        integer(self.max_history_age_ms, 1, 365*86_400_000)
        integer(self.max_estimate_age_ms, 1, 60_000)
        integer(self.min_adjusted_score_cents, 1, 10**9)


@dataclass(frozen=True, slots=True, order=True)
class Cohort:
    root: str
    side: int
    quantity: int
    delay_ms: int
    round_trip_fee_cents: int

    def __post_init__(self) -> None:
        if self.root not in TICK_CENTS or type(self.side) is not int or self.side not in (-1, 1):
            raise ValueError("cohort scope")
        integer(self.quantity, 1, 1000)
        integer(self.delay_ms, 0, 60_000)
        integer(self.round_trip_fee_cents, 2, 200_000)


@dataclass(frozen=True, slots=True)
class ReviewedFold:
    campaign: Campaign
    protocol: Protocol
    report: Report
    admission: Admission | None


@dataclass(frozen=True, slots=True)
class Observation:
    cohort: Cohort
    campaign_sha256: str
    phase: str
    window: str
    score_cents: int
    worst_net_cents: int | None


@dataclass(frozen=True, slots=True)
class CohortResult:
    cohort: Cohort
    train_count: int
    holdout_count: int
    train_campaigns: int
    holdout_campaigns: int
    unknown_train: int
    unknown_holdout: int
    haircut_cents: int | None
    holdout_misses: int
    holdout_miss_upper_bps: int
    leave_one_campaign_out_mean: Rational | None
    minimum_holdout_adjusted_score: int | None
    blockers: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class History:
    policy_sha256: str
    fold_report_sha256s: tuple[str, ...]
    fold_admission_sha256s: tuple[str | None, ...]
    completed_ms: int
    total_windows: int
    abstention_windows: int
    multi_selection_windows: int
    blocked_windows: int
    signals: tuple[str, ...]
    observations: tuple[Observation, ...]
    cohorts: tuple[CohortResult, ...]
    blockers: tuple[str, ...]
    report_sha256: str
    authority: str = "DESCRIPTIVE_WALK_FORWARD_ONLY"
    authorizes_orders: bool = False


def _cohort(k: Cohort, rows: list[Observation], p: Policy) -> CohortResult:
    train = [r for r in rows if r.phase == "TRAIN"]
    hold = [r for r in rows if r.phase == "HOLDOUT"]
    tk = {r.campaign_sha256 for r in train}
    hk = {r.campaign_sha256 for r in hold}
    unknown_train = sum(r.worst_net_cents is None for r in train)
    unknown_hold = sum(r.worst_net_cents is None for r in hold)
    blockers = set()
    if len(train) < p.min_train or len(tk) < p.min_campaigns_per_phase:
        blockers.add("INSUFFICIENT_MATCHED_TRAIN")
    if len(hold) < p.min_holdout or len(hk) < p.min_campaigns_per_phase:
        blockers.add("INSUFFICIENT_MATCHED_HOLDOUT")
    if unknown_train or unknown_hold:
        blockers.add("UNKNOWN_MATCHED_OUTCOMES")
    haircut = max((max(0, r.score_cents-r.worst_net_cents) for r in train
                   if r.worst_net_cents is not None), default=None)
    misses = 0
    adjusted = None
    deletion = None
    if haircut is not None and hold:
        adjusted = min(r.score_cents-haircut for r in hold)
        misses = sum(r.worst_net_cents is not None and
                     r.worst_net_cents < r.score_cents-haircut for r in hold)
        if adjusted < p.min_adjusted_score_cents:
            blockers.add("HOLDOUT_ADJUSTED_SCORE_BELOW_FLOOR")
    miss_upper = (((misses+unknown_hold)*10000+len(hold)-1)//len(hold)
                  if hold and haircut is not None else 10000)
    if haircut is None or miss_upper > p.max_holdout_miss_bps:
        blockers.add("HOLDOUT_RESIDUAL_MISS_LIMIT")
    if not unknown_hold and len(hk) >= 2:
        means = []
        for excluded in sorted(hk):
            remaining = [r.worst_net_cents for r in hold
                         if r.campaign_sha256 != excluded and r.worst_net_cents is not None]
            means.append(Fraction(sum(remaining), len(remaining)))
        deletion = Rational.of(min(means))
    if (deletion is None or Fraction(deletion.numerator, deletion.denominator)
            < p.minimum_leave_one_campaign_out_cents):
        blockers.add("CAMPAIGN_DELETION_NET_FLOOR")
    return CohortResult(k, len(train), len(hold), len(tk), len(hk), unknown_train,
                        unknown_hold, haircut, misses, miss_upper, deletion, adjusted,
                        tuple(sorted(blockers)))


def validate(p: Policy, seal: Claim, custodian: TrustKey,
             folds: tuple[ReviewedFold, ...], now_ms: int) -> History:
    integer(now_ms, 1, MAX_MS)
    pin = stable_hash(p)
    verify(seal, custodian, "apex-economic-witness-policy", "CUSTODIAN", pin)
    if len(folds) != len(p.folds):
        raise ValueError("exact fold roster")
    end = seal.signed_ms
    signals: set[str] = set()
    observations = []
    blockers = set()
    total = abstained = multi = blocked = 0
    admission_hashes = []
    for declared, bundle in zip(p.folds, folds, strict=True):
        c, protocol, r = bundle.campaign, bundle.protocol, bundle.report
        rv = (r.protocol_sha256, r.evidence_sha256, r.admission_sha256s, r.windows)
        if (stable_hash(c) != declared.campaign_sha256
                or stable_hash(protocol) != declared.protocol_sha256
                or protocol.campaign_sha256 != stable_hash(c)
                or r.protocol_sha256 != stable_hash(protocol)
                or r.report_sha256 != stable_hash(("apex-opportunity-tournament-v1", rv))
                or r.authority != "HISTORICAL_OPPORTUNITY_DIAGNOSTICS_ONLY"
                or r.authorizes_orders or r.authorizes_live_activation
                or (c.strategy_sha256, c.seal_sha256) != (p.strategy_sha256, p.seal_sha256)
                or model_pin(protocol) != p.model_sha256
                or not end < c.starts_ms <= c.expires_ms <= protocol.deadline_ms <= now_ms
                or tuple(w.identity for w in r.windows) != tuple(w.identity for w in protocol.windows)
                or signals & {i.signal for i in c.intents}):
            raise ValueError("fold scope, chronology or reused signal")
        end = protocol.deadline_ms
        signals.update(i.signal for i in c.intents)
        ad = bundle.admission
        if ad is not None:
            av = (ad.tournament_sha256, ad.paper_dossier_sha256, ad.policy_sha256,
                  ad.evidence_sha256, ad.selected_windows, ad.worst_clipped_net_lower_cents,
                  ad.worst_clipped_regret_upper_cents, ad.blockers,
                  ad.independent_live_requirements, ad.disposition)
            if (ad.tournament_sha256 != r.report_sha256
                    or ad.report_sha256 != stable_hash(("apex-opportunity-admission-v1", av))
                    or ad.authorizes_orders or ad.authorizes_live_activation):
                raise ValueError("fold admission binding")
        admission_hashes.append(ad.report_sha256 if ad else None)
        if declared.phase == "HOLDOUT" and (ad is None or ad.blockers or ad.disposition !=
                                           "EVIDENCE_READY_FOR_INDEPENDENT_HUMAN_REVIEW_NOT_LIVE"):
            blockers.add("HOLDOUT_INDEPENDENT_ADMISSION_MISSING_OR_BLOCKED")
        im = {i.identity: i for i in c.intents}
        contract_fees = {contract.symbol: 2*contract.fee_cents for contract in c.contracts}
        grid = {(s, f) for s in protocol.stress_ticks for f in protocol.extra_fee_cents}
        for w in r.windows:
            total += 1
            if w.blockers:
                blocked += 1
                blockers.add("FOLD_DECISION_EVIDENCE_BLOCKED")
            if not w.chosen:
                abstained += 1
                continue
            if len(w.chosen) != 1:
                multi += 1
                continue
            a = w.chosen[0]
            i = im[a.intent]
            cells = [x for x in w.cells if x.alternative == a]
            if len(cells) != len(grid) or {(x.stress_ticks, x.extra_fee_cents)
                                           for x in cells} != grid:
                raise ValueError("chosen replay grid")
            nets = [x.net_cents for x in cells if x.net_cents is not None]
            worst = min(nets) if len(nets) == len(grid) else None
            observations.append(Observation(Cohort(i.root, i.side, i.quantity, a.delay_ms,
                                                   contract_fees[i.symbol]),
                                            stable_hash(c), declared.phase, w.identity,
                                            w.declared_robust_score_cents, worst))
    groups: dict[Cohort, list[Observation]] = {}
    for row in observations:
        groups.setdefault(row.cohort, []).append(row)
    cohorts = tuple(_cohort(k, rows, p) for k, rows in sorted(groups.items()))
    if not cohorts:
        blockers.add("NO_SINGLETON_COHORTS")
    if now_ms-end > p.max_history_age_ms:
        blockers.add("STALE_WALK_FORWARD_EVIDENCE")
    values = (pin, tuple(b.report.report_sha256 for b in folds), tuple(admission_hashes),
              end, total, abstained, multi, blocked, tuple(sorted(signals)), tuple(observations),
              cohorts,
              tuple(sorted(blockers)))
    return History(*values, stable_hash(("apex-economic-witness-history-v1", values)))


@dataclass(frozen=True, slots=True)
class Estimate:
    campaign_sha256: str
    intent_sha256: str
    history_sha256: str
    model_sha256: str
    baseline_net_lower_cents: int

    def __post_init__(self) -> None:
        for h in (self.campaign_sha256, self.intent_sha256, self.history_sha256, self.model_sha256):
            digest(h)
        integer(self.baseline_net_lower_cents, -10**12, 10**12)


@dataclass(frozen=True, slots=True)
class Witness:
    dossier_sha256: str
    history_sha256: str
    evidence_sha256: str
    cohort: Cohort
    evaluated_ms: int
    expires_ms: int
    adjusted_score_cents: int | None
    blockers: tuple[str, ...]
    disposition: str
    report_sha256: str
    authority: str = "ADDITIONAL_SUPERVISED_PAPER_REVIEW_ONLY"
    establishes_expected_profit: bool = False
    authorizes_orders: bool = False
    authorizes_live_activation: bool = False


def review(c: Campaign, intent_id: str, dossier: Dossier, verdict: Verdict,
           p: Policy, model: Protocol, history: History, history_claim: Claim,
           estimate: Estimate, estimate_claim: Claim, keys: dict[str, TrustKey],
           now_ms: int) -> Witness:
    integer(now_ms, 1, MAX_MS)
    _validate_verdict(verdict)
    i = next((x for x in c.intents if x.identity == intent_id), None)
    if i is None:
        raise ValueError("current intent")
    reviewer, forecaster = keys[history_claim.key_id], keys[estimate_claim.key_id]
    distinct_keys(reviewer, forecaster, *(keys[k] for k in
                  (model.burden_key, model.qualification_key, model.capture_key)))
    verify(history_claim, reviewer, "apex-economic-witness-history-review", "RESEARCHER",
           history.report_sha256)
    verify(estimate_claim, forecaster, "apex-economic-witness-estimate", "RESEARCHER",
           stable_hash(estimate))
    hv = (history.policy_sha256, history.fold_report_sha256s, history.fold_admission_sha256s,
          history.completed_ms, history.total_windows, history.abstention_windows,
          history.multi_selection_windows, history.blocked_windows, history.signals,
          history.observations,
          history.cohorts, history.blockers)
    dv = (dossier.campaign_sha256, dossier.intent_sha256, dossier.research_sha256,
          dossier.verdict_sha256, dossier.policy_sha256, dossier.evaluated_ms, dossier.expires_ms,
          dossier.historical_intents, dossier.historical_components,
          dossier.matched_root_side_intents,
          dossier.root_side_excess_upper, dossier.research_blockers, dossier.current_blockers,
          dossier.disposition)
    if (history.report_sha256 != stable_hash(("apex-economic-witness-history-v1", hv))
            or dossier.report_sha256 != stable_hash(("apex-paper-review-dossier-v1", dv))
            or history.policy_sha256 != stable_hash(p)
            or model_pin(model) != p.model_sha256 or estimate.model_sha256 != p.model_sha256
            or (c.strategy_sha256, c.seal_sha256) != (p.strategy_sha256, p.seal_sha256)
            or estimate.campaign_sha256 != stable_hash(c)
            or estimate.intent_sha256 != stable_hash(i)
            or estimate.history_sha256 != history.report_sha256
            or dossier.campaign_sha256 != stable_hash(c) or dossier.intent_sha256 != stable_hash(i)
            or verdict.campaign_sha256 != stable_hash(c) or verdict.intent_sha256 != stable_hash(i)
            or dossier.verdict_sha256 != verdict.report_sha256
            or dossier.evaluated_ms != verdict.evaluated_ms or verdict.evaluated_ms != now_ms
            or forecaster.key_id != model.forecaster_key
            or set(history.signals) & {x.signal for x in c.intents}
            or not history.completed_ms <= history_claim.signed_ms < c.starts_ms
            or not i.created_ms <= estimate_claim.signed_ms <= now_ms):
        raise ValueError("witness scope or chronology")
    # The immediate candidate is deliberately not inferred from delayed cohorts.
    fee = next(contract.fee_cents for contract in c.contracts if contract.symbol == i.symbol)
    cohort = Cohort(i.root, i.side, i.quantity, 0, 2*fee)
    result = next((r for r in history.cohorts if r.cohort == cohort), None)
    blockers = set(history.blockers)
    score = None
    if result is None or result.haircut_cents is None:
        blockers.add("NO_MATCHED_IMMEDIATE_ECONOMIC_COHORT")
    else:
        blockers.update(result.blockers)
        score = (estimate.baseline_net_lower_cents-result.haircut_cents
                 -i.quantity*(2*model.stress_ticks[-1]*TICK_CENTS[i.root]
                              +model.extra_fee_cents[-1]))
        if score < p.min_adjusted_score_cents:
            blockers.add("ADJUSTED_CURRENT_SCORE_BELOW_FLOOR")
    if (dossier.disposition != "PAPER_CANDIDATE_FOR_HUMAN_REVIEW" or dossier.research_blockers
            or dossier.current_blockers or verdict.disposition != READY or verdict.blockers
            or dossier.authority != "HUMAN_SUPERVISED_PAPER_REVIEW_ONLY"
            or dossier.authorizes_orders or dossier.authorizes_live_activation):
        blockers.add("EXISTING_PAPER_REVIEW_NOT_READY")
    expires = min(dossier.expires_ms, verdict.expires_ms, i.expires_ms,
                  history.completed_ms+p.max_history_age_ms+1,
                  estimate_claim.signed_ms+p.max_estimate_age_ms+1)
    if expires <= now_ms:
        blockers.add("WITNESS_EXPIRED")
    contract_end = next(contract.end_ms for contract in c.contracts if contract.symbol == i.symbol)
    if ((now_ms+model.horizon_ms)*NS+model.native.max_decision_wait_ns
            >= min(c.expires_ms, contract_end)*NS):
        blockers.add("HORIZON_OUTSIDE_CAMPAIGN")
    fields = (dossier.report_sha256, history.report_sha256,
              stable_hash((history_claim, estimate, estimate_claim)), cohort, now_ms,
              expires, score, tuple(sorted(blockers)),
              "ABSTAIN" if blockers else "ADDITIONAL_PAPER_EVIDENCE_READY_FOR_HUMAN_REVIEW")
    return Witness(*fields, stable_hash(("apex-economic-witness-v1", fields)))
