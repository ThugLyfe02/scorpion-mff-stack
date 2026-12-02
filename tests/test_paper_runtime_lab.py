"""Rehearsal results must detect failures and remain reproducible without a broker."""
from __future__ import annotations

from dataclasses import asdict

from scorpion.paper_runtime_lab import run_paper_runtime_lab
from scorpion.paper_trade_updates import PaperStreamGate
from scorpion.provenance import stable_hash


def test_offline_rehearsal_is_reproducible_and_never_opens_a_network_socket(monkeypatch):
    def network_forbidden(*args, **kwargs):
        raise AssertionError("offline rehearsal attempted network access")

    monkeypatch.setattr("socket.socket", network_forbidden)
    monkeypatch.delenv("SCORPION_ALPACA_PAPER_KEY", raising=False)
    monkeypatch.delenv("SCORPION_ALPACA_PAPER_SECRET", raising=False)
    first = run_paper_runtime_lab()
    second = run_paper_runtime_lab()
    assert first == second and first.passed
    assert first.synthetic_inputs and first.network_calls == 0
    assert not any((first.authorizes_orders, first.resume_authorized, first.training_authorized,
                    first.promotion_authorized, first.certifies_deployment))
    assert len(first.cases) == 4 and all(case.passed for case in first.cases)
    assert len(first.stream_schedules) == 40
    assert all(item.passed for item in first.stream_schedules)
    assert {item.expected_ready for item in first.stream_schedules} == {True, False}
    raw = asdict(first)
    raw["evidence_sha256"] = ""
    assert stable_hash(raw) == first.evidence_sha256


def test_exhaustive_rehearsal_detects_a_broken_stream_reconciliation_fence(monkeypatch):
    actual = PaperStreamGate.reconciled

    def broken(self, token, *, clear, observations=()):
        # Deliberately discard the captured generation. The lab's independent
        # oracle must catch a late REST result clearing a newer stream revision.
        return actual(self, self.reconciliation_token(), clear=clear, observations=observations)

    monkeypatch.setattr(PaperStreamGate, "reconciled", broken)
    report = run_paper_runtime_lab()
    assert not report.passed
    failed = [item for item in report.stream_schedules if not item.passed]
    assert failed and any(item.actual_ready and not item.expected_ready for item in failed)
    assert not report.authorizes_orders and not report.certifies_deployment


def test_rehearsal_detects_false_release_of_an_uncertain_order(monkeypatch):
    from dataclasses import replace

    from scorpion.delivery import PaperDeliveryLedger

    original = PaperDeliveryLedger.reconcile

    def falsely_released(self, *args, **kwargs):
        result = original(self, *args, **kwargs)
        if "unresolved_order_state" in result.blockers:
            return replace(result, session_buy_commitment_usd=0)
        return result

    monkeypatch.setattr(PaperDeliveryLedger, "reconcile", falsely_released)
    report = run_paper_runtime_lab()
    assert not report.passed
    check = next(c for c in report.cases[0].checks
                 if c.name == "missing_order_retains_reservation")
    assert not check.passed
