"""Private operator CLI for capture-derived assets and qualification diagnostics.

Manifests are local private canonical JSON pinned by SHA-256. No network access,
broker credentials, execution, model promotion, or dynamic strategy loading.
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
from typing import Any

from . import institutional_replay_observatory as replay
from . import institutional_risk_scenarios as scenarios
from .execution_meta_labels import _fields
from .institutional_alpha_surveillance import assess
from .institutional_asset_journal import append
from .institutional_capture_checkpoint import propose
from .institutional_capture_continuity import INPUT as CONTINUITY_INPUT
from .institutional_capture_continuity import assess as assess_continuity
from .institutional_capture_health import inspect
from .institutional_capture_research import atlas, twin
from .institutional_capture_spool import _object
from .institutional_evidence_atlas import Window
from .institutional_evidence_vault import _read
from .institutional_execution_stress import INPUT as STRESS_INPUT
from .institutional_execution_stress import stress
from .institutional_execution_twin import Scenario
from .institutional_regime_qualification import INPUT as REGIME_INPUT
from .institutional_regime_qualification import qualify
from .institutional_research_velocity import measure
from .institutional_twin_calibration import CaptureSource, calibrate
from .market_intelligence_assets import digest
from .paper_artifact_io import publish_private_artifact
from .provenance import canonical_json, stable_hash


def _source(row: dict[str, Any]) -> CaptureSource:
    _fields(row, {"journal", "policy", "policy_pin", "external_head"})
    return CaptureSource(Path(row["journal"]), row["policy"], digest(row["policy_pin"]),
                         digest(row["external_head"]))


def execute(manifest: dict[str, Any], as_of_ns: int) -> dict[str, Any]:
    if manifest.get("authority") != "RESEARCH_ONLY":
        raise ValueError("compounding manifest scope")
    schema = manifest.get("schema")
    base = {"schema", "authority"}
    if schema == "scorpion.capture-atlas-input.v1":
        _fields(manifest, base | {"capture", "windows", "venue_map", "quote_age_ns",
                                  "report_delay_ns"})
        source = _source(manifest["capture"])
        rows = manifest["windows"]
        if not isinstance(rows, list) or not 1 <= len(rows) <= 2048:
            raise ValueError("atlas roster bound")
        return atlas(source.journal, source.policy, source.policy_pin, source.external_head,
                     as_of_ns=as_of_ns, windows=tuple(Window(**r) for r in rows),
                     venue_map=manifest["venue_map"], quote_age_ns=manifest["quote_age_ns"],
                     report_delay_ns=manifest["report_delay_ns"])
    if schema == "scorpion.capture-checkpoint-preview-input.v1":
        _fields(manifest, base | {"capture", "spool", "segments", "expires_ns"})
        source = _source(manifest["capture"])
        payload = propose(source.journal, Path(manifest["spool"]), source.policy,
                          source.policy_pin, prior_head=source.external_head,
                          issued_ns=as_of_ns, expires_ns=manifest["expires_ns"],
                          segments=manifest["segments"])
        preview = {"schema": "scorpion.capture-checkpoint-preview.v1",
                   "authority": "RESEARCH_ONLY", "authorization_payload": payload,
                   "witness_signature_present": False, "authorizes_orders": False}
        return {**preview, "report_sha256": stable_hash(preview)}
    if schema == scenarios.INPUT:
        return scenarios.generate(manifest, as_of_ns=as_of_ns)
    if schema == replay.INPUT:
        _fields(manifest, base | {"captures", "plan", "plan_pin"})
        captures = manifest["captures"]
        if not isinstance(captures, list) or len(captures) > 16:
            raise ValueError("observatory capture roster")
        replay_sources = {}
        for row in captures:
            source = _source(row)
            if source.policy_pin in replay_sources:
                raise ValueError("duplicate observatory capture policy")
            replay_sources[source.policy_pin] = source
        return replay.observe(manifest["plan"], replay_sources,
                              plan_pin=manifest["plan_pin"], as_of_ns=as_of_ns)
    if schema == CONTINUITY_INPUT:
        _fields(manifest, base | {"captures", "plan"})
        rows = manifest["captures"]
        if not isinstance(rows, list) or not 1 <= len(rows) <= 16:
            raise ValueError("continuity capture roster")
        continuity_sources = {}
        for row in rows:
            source = _source(row)
            if source.policy_pin in continuity_sources:
                raise ValueError("duplicate continuity capture policy")
            continuity_sources[source.policy_pin] = source
        return assess_continuity(continuity_sources, manifest["plan"], as_of_ns=as_of_ns)
    if schema == "scorpion.capture-health-input.v1":
        _fields(manifest, base | {"capture", "health_policy", "health_pin"})
        source = _source(manifest["capture"])
        return inspect(source.journal, source.policy, source.policy_pin, source.external_head,
                       health_policy=manifest["health_policy"], health_pin=manifest["health_pin"],
                       as_of_ns=as_of_ns)
    if schema == STRESS_INPUT:
        _fields(manifest, base | {"capture", "plan"})
        return stress(_source(manifest["capture"]), manifest["plan"], as_of_ns=as_of_ns)
    if schema == "scorpion.capture-twin-input.v1":
        _fields(manifest, base | {"capture", "scenario"})
        source = _source(manifest["capture"])
        return twin(source.journal, source.policy, source.policy_pin, source.external_head,
                    scenario=Scenario(**manifest["scenario"]), as_of_ns=as_of_ns)
    if schema == "scorpion.twin-calibration-input.v1":
        _fields(manifest, base | {"captures", "plan", "observation", "plan_pin", "supervisor_key",
                                  "observer_key", "account_pin"})
        sources = manifest["captures"]
        if not isinstance(sources, list) or not 1 <= len(sources) <= 16:
            raise ValueError("capture source roster")
        captures = {}
        for row in sources:
            source = _source(row)
            if source.policy_pin in captures:
                raise ValueError("duplicate capture policy")
            captures[source.policy_pin] = source
        return calibrate(manifest["plan"], manifest["observation"],
                         plan_pin=manifest["plan_pin"], supervisor_key=manifest["supervisor_key"],
                         observer_key=manifest["observer_key"], account_pin=manifest["account_pin"],
                         captures=captures, as_of_ns=as_of_ns)
    if schema == "scorpion.alpha-surveillance-input.v1":
        _fields(manifest, base | {"policy", "policy_pin", "cohorts"})
        return assess(manifest["policy"], manifest["cohorts"], pin=manifest["policy_pin"],
                      as_of_ns=as_of_ns)
    if schema == REGIME_INPUT:
        _fields(manifest, base | {"policy", "policy_pin", "benchmark", "evidence", "classifications"})
        return qualify(manifest["policy"], manifest["benchmark"], manifest["evidence"],
                       manifest["classifications"], pin=manifest["policy_pin"], as_of_ns=as_of_ns)
    if schema == "scorpion.research-velocity-input.v1":
        _fields(manifest, base | {"cohorts", "baseline", "candidate", "meter_key",
                                  "target_definition"})
        return measure(manifest["cohorts"], baseline=manifest["baseline"],
                       candidate=manifest["candidate"], meter_key=manifest["meter_key"],
                       target_definition=manifest["target_definition"], as_of_ns=as_of_ns)
    raise ValueError("unsupported compounding manifest")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--as-of-ns", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--expected-head")
    args = parser.parse_args()
    receipt: dict[str, Any] = {"authorizes_orders": False}
    try:
        if args.out.exists() or args.out.is_symlink():
            raise ValueError("output must not exist")
        if (args.archive is None) != (args.expected_head is None):
            raise ValueError("archive requires external head")
        raw = _read(args.manifest, 16 << 20, private=True)
        if hashlib.sha256(raw).hexdigest() != digest(args.manifest_sha256):
            raise ValueError("manifest pin mismatch")
        result = execute(_object(raw), args.as_of_ns)
        receipt["report_sha256"] = result["report_sha256"]
        if args.archive is not None:
            if result["schema"] != "scorpion.capture-atlas-derivation.v1":
                raise ValueError("only replayed capture atlas can enter DNA archive")
            receipt["head"] = append(args.archive, args.expected_head, result)
        try:
            publish_private_artifact(args.out, canonical_json(result).encode(), limit=16 << 20)
        except Exception:
            print(canonical_json({**receipt, "status": "PUBLICATION_FAILED"}))
            return 1
        print(canonical_json({**receipt, "status": "RESEARCH_COMPLETE"}))
        return 0
    except Exception:
        print('{"status":"COMPOUNDING_RESEARCH_REFUSED","authorizes_orders":false}')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
