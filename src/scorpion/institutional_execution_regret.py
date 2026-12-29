"""Economic replay of signed paper observations, not realized investment P&L.

Use the original reviewed capture, unchanged terminal horizon and frozen
execution alternatives. A separate reviewer attests compact replay evidence.
"""
from __future__ import annotations

from dataclasses import replace
from fractions import Fraction
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import institutional_execution_memory as memory
from .execution_meta_labels import _fields, _hex
from .institutional_benchmark import SCALE, _json_fraction
from .institutional_book import Book, BookEvent
from .institutional_capture_research import _read_reviewed, _twin_from_reviewed
from .institutional_execution_twin import Scenario
from .institutional_filings import MAX_NS
from .institutional_flow import MAX_PRICE, NS_SECOND
from .institutional_twin_calibration import CaptureSource, _verify
from .market_intelligence_assets import digest, integer
from .provenance import canonical_json, stable_hash

PLAN = "scorpion.execution-regret-plan.v1"
RESULT = "scorpion.execution-regret-entry.v1"
PREVIEW = "scorpion.execution-regret-preview-input.v1"
FINALIZE = "scorpion.execution-regret-finalize-input.v1"
MAX_WORK = 2_000_000


def signing_bytes(review: dict[str, Any]) -> bytes:
    return b"scorpion.execution-regret-review.v1\0"+canonical_json(review).encode()


def validate(plan: dict[str, Any], parent: dict[str, Any]) -> tuple[
        dict[str, Any], dict[str, Scenario]]:
    _fields(plan, {"schema", "authority", "memory_plan_sha256", "frozen_ns", "offsets_ns",
                   "reviewer_key", "max_mean_cost_ppm", "max_worst_regret_ppm"})
    if (plan["schema"], plan["authority"], plan["memory_plan_sha256"]) != (
            PLAN, "RESEARCH_ONLY", stable_hash(parent)):
        raise ValueError("regret parent binding")
    registered, cases = memory.validate_plan(parent)
    integer(plan["frozen_ns"], registered["frozen_ns"], min(s.decision_ns for s in cases.values())-1)
    reviewer = _hex(plan["reviewer_key"], 32)
    if reviewer in {_hex(parent[k], 32) for k in
                    ("supervisor_key", "observer_key", "archive_reviewer_key")}:
        raise ValueError("regret independent reviewer key required")
    offsets = plan["offsets_ns"]
    if not isinstance(offsets, list) or not 2 <= len(offsets) <= 5:
        raise ValueError("regret alternatives roster")
    for offset in offsets:
        integer(offset, -60*NS_SECOND, 60*NS_SECOND)
    if offsets != sorted(set(offsets)) or 0 not in offsets:
        raise ValueError("regret offsets order or missing original")
    for case in cases.values():
        for offset in offsets:
            # Fixed horizon, not a longer observation window for an alternative.
            integer(case.delay_ns+offset, 1, 60*NS_SECOND)
            integer(case.wait_ns-offset, 1, 60*NS_SECOND)
    integer(plan["max_mean_cost_ppm"], 0, 10**9)
    integer(plan["max_worst_regret_ppm"], 0, 10**9)
    return registered, cases


def _mark(book: Book, cutoff: int, age: int) -> list[int]:
    view = book.view()
    if cutoff-book.event_ns > age or view["book_state"] != "UNCROSSED":
        raise ValueError("regret stale or incomplete mark")
    return [view["bid_levels"][0][0], view["ask_levels"][0][0]]


def marks(case: Scenario, events: tuple[BookEvent, ...]) -> tuple[list[int], list[int]]:
    """Strict pre-cutoff reviewed book, no late pre-cutoff records or reset in window."""
    end = case.decision_ns+case.delay_ns+case.wait_ns
    book = Book(stream=case.stream, instrument=case.instrument, replenishment_ns=100_000)
    decision = None
    for event in events:
        if event.known_ns >= end:
            if event.event_ns <= end:
                raise ValueError("regret terminal ordering ambiguity")
            continue
        if event.known_ns == case.decision_ns or event.event_ns == case.decision_ns:
            raise ValueError("regret decision ordering ambiguity")
        if event.known_ns > case.decision_ns:
            if event.event_ns < case.decision_ns or event.action == "RESET":
                raise ValueError("regret late event or reset")
            if decision is None:
                decision = _mark(book, case.decision_ns, case.max_book_age_ns)
        elif decision is not None:
            raise ValueError("regret receipt order regression")
        book.apply(event)
    if decision is None:
        decision = _mark(book, case.decision_ns, case.max_book_age_ns)
    return decision, _mark(book, end, case.max_book_age_ns)


def _modeled(result: dict[str, Any], mode: str) -> list[dict[str, int]] | None:
    if mode == "AGGRESSIVE" and result["status"] == "DISPLAYED_DEPTH_SCENARIO":
        row = result["aggressive"]
        quantity = row["displayed_quantity"]
        notional = sum(r["price_nano"]*r["quantity"] for r in row["levels"])
        return [{"quantity": quantity, "notional_nano": notional}]*2
    if mode == "PASSIVE" and result["status"] == "PASSIVE_QUEUE_SENSITIVITY":
        row = result["passive"]
        return [{"quantity": row[k], "notional_nano": row[k]*row["limit_nano"]}
                for k in ("no_cancellation_credit_quantity", "cancellation_credit_quantity")]
    return None


def derive(plan: dict[str, Any], parent: dict[str, Any], entry: dict[str, Any],
           captures: dict[str, CaptureSource], *, as_of_ns: int) -> dict[str, Any]:
    registered, cases = validate(plan, parent)
    report, _, _ = memory.verify_result(entry, parent)
    integer(as_of_ns, entry["archive_review"]["reviewed_ns"], MAX_NS)
    clock = report["as_of_ns"]
    roster = {row["scenario"]["identity"]: row for row in registered["cases"]}
    pins = {row["capture_policy_sha256"] for row in roster.values()}
    if set(captures) != pins or len(pins) > 16:
        raise ValueError("regret capture roster")
    snapshots: dict[str, tuple[dict[str, Any], tuple[BookEvent, ...]]] = {}
    work = 0
    records = 0
    for pin, source in captures.items():
        if source.policy_pin != pin or plan["reviewer_key"] in (
                source.policy["producer_key"], source.policy["reviewer_key"]):
            raise ValueError("regret capture identity or reviewer conflict")
        admission, _, _, events = _read_reviewed(source.journal, source.policy, pin,
                                                source.external_head, clock)
        records += admission["records"]
        work += len(events)*(1+len(plan["offsets_ns"]))*sum(
            1 for row in roster.values() if row["capture_policy_sha256"] == pin)
        if records > 200_000 or work > MAX_WORK:
            raise ValueError("regret replay workload bound")
        snapshots[pin] = admission, events
    original = {row["case"]: row for row in report["rows"]}
    rows = []
    for ident, case in cases.items():
        pin, mode = roster[ident]["capture_policy_sha256"], roster[ident]["mode"]
        source = captures[pin]
        admission, events = snapshots[pin]
        variants = []
        for offset in plan["offsets_ns"]:
            variant = replace(case, delay_ns=case.delay_ns+offset, wait_ns=case.wait_ns-offset)
            twin = _twin_from_reviewed(admission, events, source.policy, pin, source.external_head,
                                      variant, clock)
            if offset == 0 and twin["report_sha256"] != original[ident]["derivation_sha256"]:
                raise ValueError("regret original capture or derivation differs")
            variants.append({"offset_ns": offset, "derivation_sha256": twin["report_sha256"],
                             "modeled": _modeled(twin["result"], mode)})
        decision: list[int] | None
        terminal: list[int] | None
        try:
            decision, terminal = marks(case, events)
        except ValueError:
            decision = terminal = None
        rows.append({"case": ident, "capture_head": source.external_head,
                     "capture_report_sha256": admission["report_sha256"],
                     "decision_touch": decision, "terminal_touch": terminal, "variants": variants})
    return resolve(plan, parent, entry, rows, as_of_ns=as_of_ns)


def _mid(touch: Any) -> Fraction:
    if not isinstance(touch, list) or len(touch) != 2:
        raise ValueError("regret touch")
    bid = integer(touch[0], 1, MAX_PRICE)
    ask = integer(touch[1], bid+1, MAX_PRICE)
    return Fraction(bid+ask, 2)


def _cost(case: Scenario, quantity: int, notional: int,
          decision: Fraction, terminal: Fraction) -> tuple[Fraction, Fraction, Fraction]:
    """Signed filled shortfall + opportunity mark + declared fee, as notional ppm."""
    side = 1 if case.side == "BUY" else -1
    norm = case.quantity*decision
    fill = side*(notional-quantity*decision)*SCALE/norm
    residual = side*(case.quantity-quantity)*(terminal-decision)*SCALE/norm
    fee = Fraction(quantity*case.fee_per_unit_nano*SCALE)/norm
    return fill, residual, fee


def resolve(plan: dict[str, Any], parent: dict[str, Any], entry: dict[str, Any],
            evidence: list[dict[str, Any]], *, as_of_ns: int) -> dict[str, Any]:
    registered, cases = validate(plan, parent)
    calibration, _, _ = memory.verify_result(entry, parent)
    integer(as_of_ns, entry["archive_review"]["reviewed_ns"], MAX_NS)
    observed = _verify(parent["observer_key"], "observer", entry["observation"])
    orders = {row["case"]: row for row in observed["orders"]}
    roster = {row["scenario"]["identity"]: row for row in registered["cases"]}
    original = {row["case"]: row for row in calibration["rows"]}
    if not isinstance(evidence, list) or len(evidence) != len(cases):
        raise ValueError("regret evidence roster")
    sums: list[Fraction] = []
    regret: dict[int, list[tuple[Fraction, Fraction]]] = {o: [] for o in plan["offsets_ns"]}
    flags = set(calibration["blockers"])
    rows = []
    sources: dict[str, tuple[str, str]] = {}
    for ident, row in zip(cases, evidence, strict=True):
        case = cases[ident]
        _fields(row, {"case", "capture_head", "capture_report_sha256", "decision_touch",
                     "terminal_touch", "variants"})
        ref = (digest(row["capture_head"]), digest(row["capture_report_sha256"]))
        pin = roster[ident]["capture_policy_sha256"]
        if row["case"] != ident or sources.get(pin, ref) != ref:
            raise ValueError("regret case or capture binding")
        sources[pin] = ref
        decision = terminal = None
        if row["decision_touch"] is not None and row["terminal_touch"] is not None:
            decision, terminal = _mid(row["decision_touch"]), _mid(row["terminal_touch"])
        elif row["decision_touch"] is not None or row["terminal_touch"] is not None:
            raise ValueError("regret partial mark")
        if decision is None:
            flags.add("MISSING_DECISION_OR_TERMINAL_MARK")
        order = orders.get(ident)
        pieces = actual = None
        if order is not None and order["status"] != "REJECTED" and decision is not None:
            assert terminal is not None
            qty = order["filled_quantity"]
            pieces = _cost(case, qty, qty*(order["average_price_nano"] or 0), decision, terminal)
            actual = sum(pieces, Fraction())
            sums.append(actual)
        else:
            flags.add("MISSING_COMPARABLE_OBSERVATION")
        variants = row["variants"]
        if not isinstance(variants, list) or len(variants) != len(regret):
            raise ValueError("regret variant roster")
        details = []
        for offset, variant in zip(regret, variants, strict=True):
            _fields(variant, {"offset_ns", "derivation_sha256", "modeled"})
            if integer(variant["offset_ns"], offset, offset) != offset:
                raise ValueError("regret offset binding")
            derivation = digest(variant["derivation_sha256"])
            if offset == 0 and derivation != original[ident]["derivation_sha256"]:
                raise ValueError("regret original derivation binding")
            modeled = variant["modeled"]
            differences = []
            if modeled is None:
                if offset == 0 and original[ident]["modeled_low_quantity"] is not None:
                    raise ValueError("regret original modeled evidence missing")
                flags.add("INCOMPARABLE_VARIANT")
            else:
                if not isinstance(modeled, list) or len(modeled) != 2:
                    raise ValueError("regret sensitivity roster")
                quantities = []
                for m in modeled:
                    _fields(m, {"quantity", "notional_nano"})
                    q = integer(m["quantity"], 0, case.quantity)
                    n = integer(m["notional_nano"], q, q*MAX_PRICE)
                    if ((case.side == "BUY" and n > q*case.limit_nano)
                            or (case.side == "SELL" and n < q*case.limit_nano)
                            or (roster[ident]["mode"] == "PASSIVE" and n != q*case.limit_nano)):
                        raise ValueError("regret modeled limit violation")
                    quantities.append(q)
                    if actual is not None:
                        assert decision is not None and terminal is not None
                        modeled_cost = sum(_cost(case, q, n, decision, terminal), Fraction())
                        differences.append(actual-modeled_cost)
                if (quantities[0] > quantities[1] or
                        (roster[ident]["mode"] == "AGGRESSIVE" and modeled[0] != modeled[1])):
                    raise ValueError("regret sensitivity inconsistency")
                if offset == 0 and quantities != [original[ident]["modeled_low_quantity"],
                                                  original[ident]["modeled_high_quantity"]]:
                    raise ValueError("regret original quantity binding")
            interval = None
            if len(differences) == 2:
                low, high = min(differences), max(differences)
                regret[offset].append((low, high))
                interval = [_json_fraction(low), _json_fraction(high)]
            details.append({"offset_ns": offset, "paper_minus_modeled_cost_ppm": interval})
        rows.append({"case": ident, "paper_cost_ppm": _json_fraction(actual),
                     "paper_cost_components_ppm": None if pieces is None else {
                         key: _json_fraction(value) for key, value in
                         zip(("filled_shortfall", "unfilled_opportunity", "declared_fee"),
                             pieces, strict=True)}, "alternatives": details})
    complete = not flags and len(sums) >= 5 and all(len(v) == len(cases) for v in regret.values())
    if not complete:
        flags.add("INCOMPLETE_ECONOMIC_GRID")
    mean = sum(sums, Fraction())/len(sums) if complete else None
    worst = max(high for data in regret.values() for _, high in data) if complete else None
    if mean is not None and mean > plan["max_mean_cost_ppm"]:
        flags.add("PAPER_COST_THRESHOLD")
    if worst is not None and worst > plan["max_worst_regret_ppm"]:
        flags.add("WORST_MODELED_REGRET_THRESHOLD")
    grid = []
    for offset, values in regret.items():
        grid.append({"offset_ns": offset, "comparable_cases": len(values),
                     "mean_regret_low_ppm": _json_fraction(
                         sum((low for low, _ in values), Fraction())/len(values)
                         if complete else None),
                     "mean_regret_high_ppm": _json_fraction(
                         sum((high for _, high in values), Fraction())/len(values)
                         if complete else None),
                     "worst_regret_high_ppm": _json_fraction(
                         max(high for _, high in values) if complete else None)})
    report = {"schema": "scorpion.execution-regret-report.v1", "authority": "RESEARCH_ONLY",
              "regret_plan_sha256": stable_hash(plan),
              "memory_report_sha256": calibration["report_sha256"],
              "as_of_ns": as_of_ns, "data_class": registered["data_class"], "evidence": evidence,
              "rows": rows, "grid": grid, "mean_paper_cost_ppm": _json_fraction(mean),
              "worst_paper_minus_modeled_cost_ppm": _json_fraction(worst),
              "flags": sorted(flags), "status": ("ECONOMIC_THRESHOLDS_MET_REVIEW_ONLY" if not flags
                                                  else "ECONOMIC_REVIEW_REQUIRED"),
              "actual_fees_verified": False, "market_impact_modeled": False,
              "causal_effect_verified": False, "broker_authenticity_verified": False,
              "certifies_performance": False, "authorizes_orders": False,
              "authorizes_model_promotion": False, "authorizes_training": False}
    return {**report, "report_sha256": stable_hash(report)}


def verify(entry: dict[str, Any], plan: dict[str, Any], parent: dict[str, Any],
           parent_entry: dict[str, Any]) -> dict[str, Any]:
    _fields(entry, {"schema", "authority", "regret_plan_sha256", "report", "review", "signature"})
    if (entry["schema"], entry["authority"], entry["regret_plan_sha256"]) != (
            RESULT, "RESEARCH_ONLY", stable_hash(plan)):
        raise ValueError("regret entry scope")
    report, review = entry["report"], entry["review"]
    replayed = resolve(plan, parent, parent_entry, report["evidence"], as_of_ns=report["as_of_ns"])
    if canonical_json(replayed) != canonical_json(report):
        raise ValueError("regret report replay differs")
    _fields(review, {"schema", "report_sha256", "reviewed_ns", "decision"})
    if (review["schema"], review["report_sha256"], review["decision"]) != (
            "scorpion.execution-regret-review.v1", report["report_sha256"],
            "ADMIT_RESEARCH_DIAGNOSTIC"):
        raise ValueError("regret review binding")
    integer(review["reviewed_ns"], report["as_of_ns"], MAX_NS)
    try:
        Ed25519PublicKey.from_public_bytes(_hex(plan["reviewer_key"], 32)).verify(
            _hex(entry["signature"], 64), signing_bytes(review))
    except InvalidSignature as exc:
        raise ValueError("regret review signature") from exc
    return replayed
