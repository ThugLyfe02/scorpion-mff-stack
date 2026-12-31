"""Prospective signed enrollment and independent fill-observation review.

Authenticates configured signing keys and exact payloads, not the broker,
the signers' human independence, or the truth of their timestamp claims.
No credentials, network access, dispatch, training or promotion authority.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal, cast

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import hive_fill_truth as truth
from .hive_fastlane_bundle import canonical, digest, read_report

Role = Literal["OWNER", "ENROLLMENT_WITNESS", "NATIVE", "INDEPENDENT"]
ROLES: tuple[Role, ...] = ("OWNER", "ENROLLMENT_WITNESS", "NATIVE", "INDEPENDENT")
DOMAIN = b"scorpion.hive.campaign-authority.v1\0"
MAX_ENVELOPE = 8192


def _hex(value: object, size: int = 64) -> str:
    if not isinstance(value, str) or len(value) != size or any(
        c not in "0123456789abcdef" for c in value
    ):
        raise ValueError("invalid campaign pin or key")
    return value


def _time(value: object) -> int:
    if type(value) is not int or not 1 <= value <= truth.MAX_NS:
        raise ValueError("invalid campaign clock")
    return value


@dataclass(frozen=True, slots=True)
class Policy:
    campaign_id: str
    account_pin: str
    data_class: Literal["SYNTHETIC", "DECLARED_PAPER"]
    valid_from_ns: int
    valid_until_ns: int
    owner_key: str
    witness_key: str
    native_key: str
    independent_key: str

    def __post_init__(self) -> None:
        if (not self.campaign_id or not isinstance(self.campaign_id, str)
                or not self.campaign_id.isascii() or not self.campaign_id.isalnum()
                or len(self.campaign_id) > 64
                or self.data_class not in ("SYNTHETIC", "DECLARED_PAPER")
                or _time(self.valid_from_ns) >= _time(self.valid_until_ns)):
            raise ValueError("invalid policy")
        _hex(self.account_pin)
        keys = tuple(_hex(k) for k in (
            self.owner_key, self.witness_key, self.native_key, self.independent_key,
        ))
        if len(set(keys)) != len(ROLES):
            raise ValueError("signing keys must be distinct")

    @property
    def pin(self) -> str:
        return digest(asdict(self))

    def key(self, role: Role) -> str:
        return {
            "OWNER": self.owner_key, "ENROLLMENT_WITNESS": self.witness_key,
            "NATIVE": self.native_key, "INDEPENDENT": self.independent_key,
        }[role]


def signing_bytes(role: Role, payload: dict[str, object]) -> bytes:
    if role not in ROLES:
        raise ValueError("unknown signing role")
    raw = canonical(payload)
    if len(raw) > MAX_ENVELOPE:
        raise ValueError("signature payload bound")
    return DOMAIN + role.encode("ascii") + b"\0" + raw


def _payload(policy: Policy, role: Role, envelope: dict[str, object],
             fields: set[str]) -> dict[str, object]:
    if set(envelope) != {"payload", "signature"}:
        raise ValueError("unexpected envelope")
    raw = envelope["payload"]
    if not isinstance(raw, dict) or set(raw) != fields:
        raise ValueError("unexpected payload")
    body = cast(dict[str, object], raw)
    signature = bytes.fromhex(_hex(envelope["signature"], 128))
    try:
        key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(policy.key(role)))
        key.verify(signature, signing_bytes(role, body))
    except InvalidSignature as exc:
        raise ValueError("campaign signature rejected") from exc
    return body


def _scope(policy: Policy, trusted_pin: str, plan: truth.Plan) -> None:
    if (_hex(trusted_pin) != policy.pin
            or plan.account_pin != policy.account_pin or plan.data_class != policy.data_class
            or not policy.valid_from_ns <= plan.frozen_ns < plan.close_ns
            or plan.close_ns + plan.max_observation_delay_ns > policy.valid_until_ns):
        raise ValueError("campaign policy binding")


def owner_payload(policy: Policy, plan: truth.Plan, signed_ns: int) -> dict[str, object]:
    return {"schema": "hive-campaign-plan-v1", "policy_sha256": policy.pin,
            "campaign_id": policy.campaign_id, "plan_sha256": plan.pin, "signed_ns": signed_ns}


def enrollment_payload(policy: Policy, plan: truth.Plan, owner: dict[str, object],
                       enrolled_ns: int) -> dict[str, object]:
    return {"schema": "hive-campaign-enrollment-v1", "policy_sha256": policy.pin,
            "campaign_id": policy.campaign_id, "plan_sha256": plan.pin,
            "owner_envelope_sha256": digest(owner), "enrolled_ns": enrolled_ns}


def observation_payload(policy: Policy, plan: truth.Plan, enrollment_pin: str,
                        observation: truth.Observation, signed_ns: int) -> dict[str, object]:
    return {"schema": "hive-campaign-observation-v1", "policy_sha256": policy.pin,
            "campaign_id": policy.campaign_id, "plan_sha256": plan.pin,
            "enrollment_sha256": _hex(enrollment_pin), "source": observation.source,
            "observation_sha256": digest(asdict(observation)), "signed_ns": signed_ns}


def _verify_enrollment(policy: Policy, trusted_pin: str, plan: truth.Plan,
                      owner: dict[str, object], witness: dict[str, object],
                      *, as_of_ns: int) -> dict[str, object]:
    """Check signed declaration ordering; does not authenticate their clocks."""
    _scope(policy, trusted_pin, plan)
    now = _time(as_of_ns)
    signed = _payload(policy, "OWNER", owner, {
        "schema", "policy_sha256", "campaign_id", "plan_sha256", "signed_ns",
    })
    signed_ns = _time(signed["signed_ns"])
    if signed != owner_payload(policy, plan, signed_ns):
        raise ValueError("owner scope mismatch")
    enrolled = _payload(policy, "ENROLLMENT_WITNESS", witness, {
        "schema", "policy_sha256", "campaign_id", "plan_sha256",
        "owner_envelope_sha256", "enrolled_ns",
    })
    enrolled_ns = _time(enrolled["enrolled_ns"])
    first = min(intent.decision_ns for intent in plan.intents)
    if (enrolled != enrollment_payload(policy, plan, owner, enrolled_ns)
            or not plan.frozen_ns <= signed_ns <= enrolled_ns < first
            or enrolled_ns > now):
        raise ValueError("enrollment timing or binding")
    return {
        "schema": "hive-campaign-enrollment-review-v1", "authority": "RESEARCH_REVIEW_ONLY",
        "policy_sha256": policy.pin, "plan_sha256": plan.pin,
        "enrollment_sha256": digest(witness), "owner_envelope_sha256": digest(owner),
        "enrolled_ns": enrolled_ns, "configured_signatures_verified": True,
        "externally_timestamped": False, "authorizes_orders": False,
    }


def enrollment_review(policy: Policy, trusted_pin: str, plan: truth.Plan,
                      owner: dict[str, object], witness: dict[str, object],
                      *, as_of_ns: int) -> dict[str, object]:
    """The online enrollment check must run before the first decision."""
    report = _verify_enrollment(policy, trusted_pin, plan, owner, witness, as_of_ns=as_of_ns)
    if as_of_ns >= min(intent.decision_ns for intent in plan.intents):
        raise ValueError("prospective enrollment window elapsed")
    body = {**report, "review_as_of_ns": as_of_ns}
    return {**body, "review_sha256": digest(body)}


def _observer(policy: Policy, plan: truth.Plan, enrollment_pin: str,
              observation: truth.Observation, envelope: dict[str, object],
              role: Literal["NATIVE", "INDEPENDENT"], now: int) -> str:
    body = _payload(policy, role, envelope, {
        "schema", "policy_sha256", "campaign_id", "plan_sha256", "enrollment_sha256",
        "source", "observation_sha256", "signed_ns",
    })
    signed = _time(body["signed_ns"])
    if (observation.source != role
            or body != observation_payload(policy, plan, enrollment_pin, observation, signed)
            or not observation.observed_ns <= signed <= plan.close_ns + plan.max_observation_delay_ns
            or signed > now):
        raise ValueError("observer scope or signature time")
    return digest(asdict(observation))


def qualify(policy: Policy, trusted_pin: str, plan: truth.Plan,
            owner: dict[str, object], witness: dict[str, object], expected_enrollment: str,
            enrollment_record: dict[str, object], expected_record: str,
            native: truth.Observation, native_envelope: dict[str, object],
            independent: truth.Observation, independent_envelope: dict[str, object],
            *, as_of_ns: int) -> dict[str, object]:
    """Verify pre-enrollment, role-specific signatures and complete fill truth.

    The caller must retain both expected pins prospectively and separately;
    this function cannot determine when those pins were actually retained.
    """
    now = _time(as_of_ns)
    enrollment = _verify_enrollment(policy, trusted_pin, plan, owner, witness, as_of_ns=now)
    if (_hex(expected_enrollment) != enrollment["enrollment_sha256"]
            or not plan.close_ns <= now <= policy.valid_until_ns):
        raise ValueError("untrusted enrollment or review window")
    clock = _time(enrollment_record.get("review_as_of_ns"))
    reproduced = enrollment_review(policy, trusted_pin, plan, owner, witness, as_of_ns=clock)
    if (_hex(expected_record) != digest(enrollment_record)
            or canonical(enrollment_record) != canonical(reproduced)):
        raise ValueError("prospective enrollment receipt mismatch")
    native_pin = _observer(policy, plan, expected_enrollment, native, native_envelope, "NATIVE", now)
    independent_pin = _observer(policy, plan, expected_enrollment, independent,
                                independent_envelope, "INDEPENDENT", now)
    report = truth.assess(plan, plan.pin, native, native_pin, independent, independent_pin)
    matched = report["disposition"] == "MATCHED_DECLARED_FILLS"
    body = {
        "schema": "hive-campaign-authority-review-v1", "authority": "RESEARCH_REVIEW_ONLY",
        "data_class": policy.data_class, "policy_sha256": trusted_pin, "review_as_of_ns": now,
        "plan_sha256": plan.pin, "enrollment_sha256": expected_enrollment,
        "enrollment_record_sha256": expected_record,
        "owner_envelope_sha256": digest(owner), "native_envelope_sha256": digest(native_envelope),
        "independent_envelope_sha256": digest(independent_envelope),
        "fill_truth_sha256": report["report_sha256"], "fill_truth": report,
        "disposition": "SIGNED_DECLARED_FILL_REVIEW" if matched else "FILL_REVIEW_REFUSED",
        "configured_signatures_verified": True, "distinct_keys_verified": True,
        "broker_identity_authenticated": False, "independent_key_custody_verified": False,
        "externally_timestamped": False, "authorizes_orders": False,
        "authorizes_training": False, "authorizes_deployment": False,
    }
    return {**body, "review_sha256": digest(body)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    for name in ("enroll-review", "qualify"):
        sub = subs.add_parser(name)
        for field in ("policy", "plan", "owner", "witness"):
            sub.add_argument("--" + field, type=Path, required=True)
        sub.add_argument("--policy-pin", required=True)
        sub.add_argument("--as-of-ns", type=int, required=True)
        if name == "qualify":
            sub.add_argument("--enrollment-pin", required=True)
            sub.add_argument("--enrollment-record", type=Path, required=True)
            sub.add_argument("--enrollment-record-pin", required=True)
            for field in ("native", "native-envelope", "independent", "independent-envelope"):
                sub.add_argument("--" + field, type=Path, required=True)
    args = parser.parse_args()
    try:
        policy = Policy(**cast(dict[str, Any], read_report(args.policy)))
        plan = truth.load_plan(args.plan)
        owner, witness = read_report(args.owner), read_report(args.witness)
        if args.command == "enroll-review":
            result = enrollment_review(policy, args.policy_pin, plan, owner, witness,
                                       as_of_ns=args.as_of_ns)
            success = True
        else:
            result = qualify(policy, args.policy_pin, plan, owner, witness, args.enrollment_pin,
                             read_report(args.enrollment_record), args.enrollment_record_pin,
                             truth.load_observation(args.native), read_report(args.native_envelope),
                             truth.load_observation(args.independent),
                             read_report(args.independent_envelope), as_of_ns=args.as_of_ns)
            success = result["disposition"] == "SIGNED_DECLARED_FILL_REVIEW"
        print(json.dumps(result, sort_keys=True))
    except (ValueError, TypeError, KeyError, OSError, RecursionError):
        print("CAMPAIGN_AUTHORITY_REVIEW_REFUSED", file=sys.stderr)
        raise SystemExit(1) from None
    raise SystemExit(0 if success else 1)


if __name__ == "__main__":
    main()
