"""Cross-source graph tests with genuine local fixtures and no external requests."""
from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scorpion.causal_features import paper_features_from_records
from scorpion.config import load_forward_rules
from scorpion.delivery import PaperDeliveryLedger, PaperOrderRecord, PaperOrderRequest
from scorpion.paper_assurance_case import _verify_order_validity, build_assurance_case
from scorpion.paper_checkpoint import (
    PaperCheckpointWitness,
    load_checkpoint_trust,
    prepare_checkpoint,
)
from scorpion.paper_evidence_collector import collect_venue_artifact
from scorpion.paper_venue import cancel_paper_order, dispatch_paper_intent, recover_paper_orders
from scorpion.provenance import canonical_json, stable_hash
from scorpion.session_service import Journal, journal_receipt_path, read_verified_paper_records
from tests.test_external_paper_delivery import (
    ACCOUNT,
    CLOSE,
    DAY,
    NOW,
    OPEN,
    POLICY,
    _capture_transport,
    _worker_fixture,
)
from tests.test_external_paper_delivery import adapter as adapter_fixture
from tests.test_external_paper_delivery import ledger as ledger_fixture


def pin(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, value):
    path.write_text(canonical_json(value))
    return path


@pytest.fixture
def case(tmp_path, monkeypatch):
    ledger = ledger_fixture.__wrapped__(tmp_path)
    adapter = adapter_fixture.__wrapped__(monkeypatch)
    worker, remote, source, seq, row = _worker_fixture(tmp_path, ledger, adapter, monkeypatch)
    worker._audit.close()
    obj, head = ledger
    _, venue = adapter
    status = dispatch_paper_intent(
        obj, venue, journal=source.path, seq=seq, expected_head=head,
        latch_path=tmp_path / "synthetic", clock=lambda: NOW,
    )
    status = recover_paper_orders(obj, venue, expected_head=status.chain_sha256, clock=lambda: NOW)
    status = cancel_paper_order(
        obj, venue, client_id=status.orders[0].client_id,
        expected_head=status.chain_sha256, clock=lambda: NOW,
    )
    remote["now"] = NOW + timedelta(seconds=1)
    remote["orders"][0].update(status="canceled", canceled_at=remote["now"].isoformat(),
                                updated_at=remote["now"].isoformat())
    status = recover_paper_orders(obj, venue, expected_head=status.chain_sha256,
                                  clock=lambda: remote["now"])
    journal = tmp_path / "sealed.jsonl"
    writer = Journal(journal)
    for original in map(json.loads, source.path.read_text().splitlines()):
        original.pop("seq")
        writer.submit(original)
    writer.submit({"kind": "session_end", "ts_utc": CLOSE.isoformat()})
    writer.close()
    audit = tmp_path / "sealed-audit.jsonl"
    writer = Journal(audit)
    writer.submit({"kind": "worker_start", "authority": "RESEARCH_ONLY",
                   "authorization_sha256": worker._authorization.digest,
                   "policy_sha256": POLICY.digest, "ledger_head": head})
    writer.submit({"kind": "worker_disposition", "authority": "RESEARCH_ONLY",
                   "intent_seq": seq, "call_id": "a", "role": "INITIAL",
                   "source_record_sha256": stable_hash(row), "disposition": "DURABLE_DISPATCH",
                   "reason": "CANCELLED", "elapsed_from_offer_ns": 30_000_000})
    for phase in ("dispatch", "offer_to_durable_observed"):
        writer.submit({"kind": "worker_latency", "authority": "RESEARCH_ONLY", "phase": phase,
                       "intent_seq": seq, "elapsed_ns": 10_000_000})
    writer.submit({"kind": "worker_shutdown_final", "authority": "RESEARCH_ONLY", "blockers": [],
                   "ledger_head": status.chain_sha256, "ts_utc": CLOSE.isoformat()})
    writer.close()
    venue_path = tmp_path / "venue.json"
    collect_venue_artifact(account_id=ACCOUNT, session_date=DAY, output=venue_path,
                           transport=_capture_transport(remote, []),
                           clock=lambda: CLOSE+timedelta(minutes=1))
    key = Ed25519PrivateKey.generate()
    trust_path = write(tmp_path / "custody-trust.json", {
        "schema": "scorpion.paper-checkpoint-trust.v1", "authority": "CHECKPOINT_ONLY",
        "account_ref": ACCOUNT, "session_date": DAY, "risk_sha256": POLICY.digest,
        "witness_id": "synthetic-custodian",
        "witness_public_key_hex": key.public_key().public_bytes_raw().hex(),
        "client_certificate_sha256": "f"*64,
        "endpoint": "https://custodian.example/v2/paper-checkpoints",
        "registered_ts_utc": OPEN-timedelta(days=1), "expires_ts_utc": CLOSE+timedelta(days=1),
    })
    trust = load_checkpoint_trust(trust_path, pin(trust_path))
    db = tmp_path / "witness.db"
    PaperCheckpointWitness.initialize(db, trust)
    request = prepare_checkpoint(ledger_path=obj.path, policy=POLICY, trust=trust,
                                 captured_at=CLOSE+timedelta(minutes=2))
    receipt_path = tmp_path / "receipt.json"
    receipt_path.write_bytes(PaperCheckpointWitness(db, trust, key).accept(
        request, now=CLOSE+timedelta(minutes=2, seconds=1),
    ))
    roles = {"risk_policy": tmp_path / "risk.json", "worker_authorization": tmp_path / "worker.json",
             "source_journal": journal, "worker_audit": audit, "venue_source": venue_path,
             "checkpoint_trust": trust_path, "checkpoint_receipt": receipt_path}
    manifest = {"schema": "scorpion.paper-assurance-case.v1", "authority": "RECOVERY_REVIEW_ONLY",
                "session_date": DAY, "account_ref": ACCOUNT,
                "ledger": {"path": str(obj.path), "head": status.chain_sha256},
                "artifacts": {name: {"path": path.name, "sha256": pin(path)}
                              for name, path in roles.items()}}
    path = write(tmp_path / "case.json", manifest)
    return path, roles, obj, remote


def run(case):
    return build_assurance_case(case_path=case[0], case_pin=pin(case[0]),
                                as_of=CLOSE+timedelta(minutes=3))


def test_recomputes_originals_without_mutation_and_is_deterministic(case):
    path, roles, ledger, remote = case
    originals = {name: pin(source) for name, source in roles.items()}
    head = ledger.status().chain_sha256
    requests = (remote["posts"], remote["deletes"])
    first, second = run(case), run(case)
    assert first == second
    assert first.status == "EVIDENCE_LINKS_CHECKED" and not first.repair_frontier
    assert all(node.state == "VERIFIED" for node in first.nodes)
    assert not first.authorizes_orders and not first.resume_authorized
    assert not first.certifies_economics and not first.custody_independence_verified
    assert not first.vendor_authenticity_verified and not first.authorizes_training
    assert originals == {name: pin(source) for name, source in roles.items()}
    assert ledger.status().chain_sha256 == head
    assert (remote["posts"], remote["deletes"]) == requests
    assert not list(path.parent.glob("scorpion-assurance-*"))


@pytest.mark.parametrize("role", ["risk_policy", "worker_authorization", "source_journal",
                                  "worker_audit", "venue_source", "checkpoint_receipt"])
def test_pin_tampering_blocks_dependent_checks_and_surfaces_root(case, role):
    case[1][role].write_bytes(b"tampered")
    report = run(case)
    nodes = {node.name: node for node in report.nodes}
    assert nodes["input:"+role].state == "INVALID"
    assert nodes["reconciliation"].state == "BLOCKED"
    frontier = {item.node: item for item in report.repair_frontier}
    assert "input:"+role in frontier and frontier["input:"+role].downstream_checks
    assert not report.authorizes_orders


def test_missing_inputs_remain_missing_and_not_false_success(case):
    manifest = json.loads(case[0].read_bytes())
    del manifest["artifacts"]["venue_source"]
    del manifest["artifacts"]["checkpoint_receipt"]
    write(case[0], manifest)
    report = run(case)
    assert report.status == "REVIEW_REQUIRED"
    assert {item.node for item in report.repair_frontier} == {
        "input:venue_source", "input:checkpoint_receipt",
    }


def test_missing_journal_seal_is_an_integrity_failure(case):
    journal_receipt_path(case[1]["source_journal"]).unlink()
    report = run(case)
    assert next(node for node in report.nodes if node.name == "input:source_journal").state == (
        "INVALID"
    )


def test_valid_repin_cannot_hide_cross_account_scope_conflict(case):
    manifest = json.loads(case[0].read_bytes())
    manifest["account_ref"] = "different-account"
    write(case[0], manifest)
    report = run(case)
    assert next(node for node in report.nodes if node.name == "policy").state == "INVALID"
    assert report.repair_frontier[0].node == "policy"


def test_stale_head_is_not_replaced_by_observed_current_head(case):
    manifest = json.loads(case[0].read_bytes())
    manifest["ledger"]["head"] = "1"*64
    write(case[0], manifest)
    report = run(case)
    assert next(node for node in report.nodes if node.name == "ledger").state == "INVALID"
    assert report.ledger_head == "1"*64


def test_future_evidence_cannot_be_admitted_as_of_earlier_time(case):
    report = build_assurance_case(case_path=case[0], case_pin=pin(case[0]), as_of=CLOSE)
    assert {node.name for node in report.nodes if node.state == "INVALID"} == {"custody", "venue"}


def test_manifest_rejects_invalid_pin_alias_roles_and_unrecognized_authority(case):
    with pytest.raises(ValueError, match="pin mismatch"):
        build_assurance_case(case_path=case[0], case_pin="0"*64,
                             as_of=CLOSE+timedelta(minutes=3))
    manifest = json.loads(case[0].read_bytes())
    manifest["artifacts"]["checkpoint_trust"] = manifest["artifacts"]["risk_policy"]
    write(case[0], manifest)
    with pytest.raises(ValueError, match="distinct files"):
        run(case)
    manifest["authority"] = "AUTHORIZE_ORDERS"
    write(case[0], manifest)
    with pytest.raises(ValueError, match="schema"):
        run(case)


def test_recomputed_disposition_conflict_does_not_trust_new_hash(case):
    audit = case[1]["worker_audit"]
    rows = [json.loads(line) for line in audit.read_text().splitlines()]
    changed = audit.with_name("changed-audit.jsonl")
    writer = Journal(changed)
    for row in rows:
        row.pop("seq")
        if row["kind"] == "worker_disposition":
            row["disposition"] = "NOT_DISPATCHED"
        writer.submit(row)
    writer.close()
    manifest = json.loads(case[0].read_bytes())
    manifest["artifacts"]["worker_audit"] = {"path": changed.name, "sha256": pin(changed)}
    write(case[0], manifest)
    report = run(case)
    assert next(node for node in report.nodes if node.name == "operations").state == "INVALID"
    assert "operations" in {item.node for item in report.repair_frontier}


def test_cli_output_is_private_exclusive_and_lab_remains_offline(case, capsys):
    from scorpion.exec_cli import main

    output = case[0].with_name("report.json")
    args = ["paper-assurance-case", "--case", str(case[0]), "--case-sha256", pin(case[0]),
            "--as-of", (CLOSE+timedelta(minutes=3)).isoformat(), "--out", str(output)]
    assert main(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["report_sha256"] == run(case).report_sha256
    original = output.read_bytes()
    assert output.stat().st_mode & 0o077 == 0
    assert main(args) == 1
    capsys.readouterr()
    assert output.read_bytes() == original
    assert main(["paper-runtime-lab"]) == 0
    lab = json.loads(capsys.readouterr().out)
    assert lab["passed"] and lab["network_calls"] == 0 and not lab["authorizes_orders"]


def test_fault_injected_derived_report_cannot_change_authority(case, monkeypatch):
    import scorpion.paper_assurance_case as module

    original = module.build_campaign_report

    def incomplete(**kwargs):
        return replace(original(**kwargs), blockers=("synthetic_incomplete_capture",))

    monkeypatch.setattr(module, "build_campaign_report", incomplete)
    report = run(case)
    assert report.status == "REVIEW_REQUIRED"
    assert "operations" in {row.node for row in report.repair_frontier}
    assert not report.authorizes_orders and not report.authorizes_promotion


def replace_journal(path, transform):
    replacement = path.with_name("replacement-"+path.name)
    writer = Journal(replacement)
    for row in map(json.loads, path.read_text().splitlines()):
        row.pop("seq")
        writer.submit(transform(row))
    writer.close()
    return replacement


def test_repinned_authorization_and_audit_must_bind_actual_genesis(case):
    path, roles, _, _ = case
    auth = json.loads(roles["worker_authorization"].read_bytes())
    auth["opening_ledger_head"] = "e"*64
    write(roles["worker_authorization"], auth)

    def transform(row):
        if row["kind"] == "worker_start":
            row.update(ledger_head="e"*64,
                       authorization_sha256=pin(roles["worker_authorization"]))
        return row

    audit = replace_journal(roles["worker_audit"], transform)
    manifest = json.loads(path.read_bytes())
    manifest["artifacts"]["worker_authorization"]["sha256"] = pin(roles["worker_authorization"])
    manifest["artifacts"]["worker_audit"] = {"path": audit.name, "sha256": pin(audit)}
    write(path, manifest)
    report = run(case)
    nodes = {node.name: node for node in report.nodes}
    assert nodes["authorization"].state == "VERIFIED"
    assert nodes["ledger"].state == "VERIFIED"
    assert nodes["source_bindings"].state == "INVALID"
    assert report.status == "REVIEW_REQUIRED"


def test_repinned_changed_intent_and_disposition_cannot_bind_original_dispatch(case):
    path, roles, _, _ = case

    def transform(row):
        if row["kind"] == "intent":
            row["limit"] = "10.01"
        return row

    source = replace_journal(roles["source_journal"], transform)
    changed = next(row for row in map(json.loads, source.read_text().splitlines())
                   if row["kind"] == "intent")

    def update_disposition(row):
        if row["kind"] == "worker_disposition":
            row["source_record_sha256"] = stable_hash(changed)
        return row

    audit = replace_journal(roles["worker_audit"], update_disposition)
    manifest = json.loads(path.read_bytes())
    for role, artifact in (("source_journal", source), ("worker_audit", audit)):
        manifest["artifacts"][role] = {"path": artifact.name, "sha256": pin(artifact)}
    write(path, manifest)
    report = run(case)
    assert next(node for node in report.nodes if node.name == "source_bindings").state == "INVALID"
    assert report.status == "REVIEW_REQUIRED"


def test_native_nanosecond_clocks_obey_as_of_even_when_datetime_fields_do(case):
    path, roles, _, _ = case

    def transform(row):
        if row["kind"] == "session_end":
            row["recv_wall_ns"] = int((CLOSE+timedelta(minutes=4)).timestamp())*1_000_000_000
            row["ts_event_ns"] = int(CLOSE.timestamp())*1_000_000_000
        return row

    source = replace_journal(roles["source_journal"], transform)
    manifest = json.loads(path.read_bytes())
    manifest["artifacts"]["source_journal"] = {"path": source.name, "sha256": pin(source)}
    write(path, manifest)
    report = run(case)
    assert next(node for node in report.nodes if node.name == "journal_seals").state == "INVALID"


def inject_reconstructed_order(monkeypatch, change):
    """Fault the derived lineage seam while original files/pins remain verified."""
    original = PaperDeliveryLedger.inspect_lineage

    def altered(self, **kwargs):
        state = original(self, **kwargs)
        if kwargs["anchor_sequence"] == 1:
            state = replace(state, orders=(change(state.orders[0]),)+state.orders[1:])
        return state

    monkeypatch.setattr(PaperDeliveryLedger, "inspect_lineage", altered)


@pytest.mark.parametrize("field", ["deadline", "admit_until", "missing_admit_until", "dispatched_at"])
def test_independently_reconstructs_validity_even_if_recovered_terms_are_widened(
    case, monkeypatch, field,
):
    def widen(order):
        request = order.request
        if field == "dispatched_at":
            return replace(order, dispatched_at=request.admit_until+timedelta(microseconds=1))
        value = (None if field == "missing_admit_until" else
                 getattr(request, field)+timedelta(seconds=1))
        key = "admit_until" if field == "missing_admit_until" else field
        return replace(order, request=replace(request, **{key: value}))

    inject_reconstructed_order(monkeypatch, widen)
    report = run(case)
    nodes = {node.name: node for node in report.nodes}
    assert nodes["ledger"].state == nodes["custody"].state == "VERIFIED"
    assert nodes["source_bindings"].state == "INVALID"
    assert report.status == "REVIEW_REQUIRED" and not report.authorizes_orders


@pytest.mark.parametrize("flag,value", [
    ("signal_ingress_enabled", False), ("latch_armed", False),
    ("market_capture_enabled", False), ("market_dataset", "UNAPPROVED"),
    ("market_schema", "bars-1m"),
])
def test_repinned_header_cannot_claim_unarmed_or_uncaptured_session(case, flag, value):
    path, roles, _, _ = case

    def transform(row):
        if row["kind"] == "session_start":
            row[flag] = value
        return row

    source = replace_journal(roles["source_journal"], transform)
    manifest = json.loads(path.read_bytes())
    manifest["artifacts"]["source_journal"] = {"path": source.name, "sha256": pin(source)}
    write(path, manifest)
    report = run(case)
    assert next(node for node in report.nodes if node.name == "journal_seals").state == "INVALID"


@pytest.mark.parametrize("barrier", [
    {"kind": "latch"}, {"kind": "market_gap"}, {"kind": "market_withdrawal"},
    {"kind": "session_end"}, {"kind": "decision", "reason": "blocked:no_trade_latch"},
    {"kind": "decision", "action": "blocked:conflicting_signal_create"},
    {"kind": "market_receipt", "recv_wall_ns": int(NOW.timestamp())*1_000_000_000+1},
])
def test_prefix_barrier_or_future_receipt_is_checked_at_exact_dispatch_prefix(
    case, monkeypatch, barrier,
):
    path, roles, _, _ = case
    source = roles["source_journal"].with_name("barrier-source.jsonl")
    writer = Journal(source)
    rows = list(map(json.loads, roles["source_journal"].read_text().splitlines()))
    for row in rows[:-1]:
        row.pop("seq")
        writer.submit(row)
    writer.submit({"ts_utc": NOW.isoformat(), **barrier})
    final = rows[-1]
    final.pop("seq")
    writer.submit(final)
    writer.close()
    manifest = json.loads(path.read_bytes())
    manifest["artifacts"]["source_journal"] = {"path": source.name, "sha256": pin(source)}
    write(path, manifest)
    # The actual earlier prefix excludes the later interruption. It stays valid.
    clean = run(case)
    assert next(node for node in clean.nodes if node.name == "source_bindings").state == "VERIFIED"
    # A retained prefix that includes the barrier cannot justify a reservation.
    prefix = hashlib.sha256(b"".join(source.read_bytes().splitlines(keepends=True)[:-1])).hexdigest()
    inject_reconstructed_order(monkeypatch, lambda order: replace(
        order, request=replace(order.request, prefix_sha256=prefix),
    ))
    report = run(case)
    assert next(node for node in report.nodes if node.name == "ledger").state == "VERIFIED"
    assert next(node for node in report.nodes if node.name == "source_bindings").state == "INVALID"


@pytest.mark.parametrize("role", ["INITIAL", "CHASE", "EXIT"])
def test_each_role_reconstructs_its_frozen_window_and_inclusive_admission_boundary(tmp_path, role):
    from tests.test_paper_equity import SCHEDULE, fixture

    journal = fixture(tmp_path / "full-capture.jsonl")
    receipt, records = read_verified_paper_records(journal)
    features = paper_features_from_records(receipt, records).rows
    feature = next(row for row in features if row.role == ("INITIAL" if role == "EXIT" else role))
    candidate = (next(row for row in records if row["kind"] == "conditional_exit_intent")
                 if role == "EXIT" else records[feature.intent_seq-1])
    created = datetime.fromisoformat(candidate["ts_utc"])
    deadline = (SCHEDULE.chase_ts if role == "INITIAL" else
                SCHEDULE.chase_ts+timedelta(seconds=60) if role == "CHASE" else
                SCHEDULE.exit_ts+timedelta(seconds=60))
    admitted = created+timedelta(seconds=10 if role == "EXIT" else 3)
    request = PaperOrderRequest("a", role, "XYZ", 6, Decimal(10), "a"*64, "b"*64,
                                candidate["seq"], created, deadline, admitted)
    order = PaperOrderRecord(request, request.client_id(POLICY), admitted)
    _verify_order_validity(order, candidate, feature, (OPEN, CLOSE), load_forward_rules())
    with pytest.raises(ValueError, match="outside original validity"):
        _verify_order_validity(replace(order, dispatched_at=admitted+timedelta(microseconds=1)),
                               candidate, feature, (OPEN, CLOSE), load_forward_rules())
    changed = dict(candidate)
    changed["scheduled_exit_ts_utc"] = (SCHEDULE.exit_ts+timedelta(seconds=1)).isoformat()
    with pytest.raises(ValueError, match="schedule mismatch"):
        _verify_order_validity(order, changed, feature, (OPEN, CLOSE), load_forward_rules())
