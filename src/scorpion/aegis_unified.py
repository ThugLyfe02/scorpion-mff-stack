"""Candidate-bound offline qualification across original research and economic inputs.

A manifest binds declared identities, not proof that a particular binary ran.
The dossier never issues execution or promotion permissions.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .aegis_arena import _pin
from .aegis_cycle import Source
from .aegis_firewall import FirewallReport, review_firewall
from .aegis_science import _aware, _digest
from .aegis_singularity import SingularityReport, review_singularity
from .execution_meta_labels import _fields, _text
from .paper_qualification import (
    PaperQualificationDossier,
    _root,
    _study,
    assess_paper_study,
)
from .provenance import stable_hash


@dataclass(frozen=True, slots=True)
class UnifiedQualification:
    manifest_sha256: str
    candidate_artifact_sha256: str
    reference_artifact_sha256: str
    firewall: FirewallReport
    singularity: SingularityReport
    economic: PaperQualificationDossier
    blockers: tuple[str, ...]
    status: str
    report_sha256: str
    authority: str = "RESEARCH_REVIEW_ONLY"
    authorizes_orders: bool = False
    authorizes_training: bool = False
    authorizes_promotion: bool = False
    certifies_binary_execution: bool = False


def review_unified(
    manifest: Path, manifest_pin: str, *, registry: Path, inputs: Path,
    expected_chain: str, as_of: datetime,
) -> UnifiedQualification:
    if not _aware(as_of) or as_of > datetime.now(UTC):
        raise ValueError("unified qualification clock")
    _digest(expected_chain)
    cfg = _pin(manifest, manifest_pin, 32768)
    _fields(cfg, {"schema", "authority", "candidate_artifact_sha256",
                  "reference_artifact_sha256", "sources"})
    if cfg["schema"] != "scorpion.unified-qualification.v1" or (
        cfg["authority"] != "RESEARCH_ONLY"
    ):
        raise ValueError("unified authority")
    candidate, reference = (_text(cfg[k]) for k in
                            ("candidate_artifact_sha256", "reference_artifact_sha256"))
    _digest(candidate)
    _digest(reference)
    if candidate == reference:
        raise ValueError("unified distinct artifacts required")
    raw = cfg["sources"]
    names = ("graph", "court", "hydra", "ghost", "omega", "firewall", "singularity",
             "measurements", "study", "root")
    _fields(raw, set(names))
    sources = {}
    for name in names:
        row = raw[name]
        _fields(row, {"path", "sha256"})
        sources[name] = Source(manifest.parent / _text(row["path"]), _text(row["sha256"]))
    root, study = sources["root"], sources["study"]
    registration = _study(study.path, study.sha256, inputs, _root(root.path, root.sha256))
    if registration.kind != "PAIRED_ECONOMIC_TRIAL":
        raise ValueError("unified requires prospective economic trial")
    incumbent, challenger = registration.arms
    if (incumbent.artifact_hash, challenger.artifact_hash) != (reference, candidate):
        raise ValueError("unified economic artifact mismatch")
    simplification = sources["singularity"]
    policy = _pin(simplification.path, simplification.sha256, 32768)
    if (policy["reference_revision"], policy["candidate_revision"]) != (reference, candidate):
        raise ValueError("unified computational artifact mismatch")
    constitution = sources["firewall"]
    fire_policy = _pin(constitution.path, constitution.sha256, 16384)
    if policy["candidate"] != fire_policy["candidate"]:
        raise ValueError("unified predictive candidate mismatch")
    firewall = review_firewall(
        policy=constitution.path, policy_pin=constitution.sha256,
        graph=sources["graph"], court=sources["court"], hydra=sources["hydra"],
        ghost=sources["ghost"], omega=sources["omega"], as_of=as_of,
    )
    measurement = sources["measurements"]
    court = sources["court"]
    singularity = review_singularity(
        policy=simplification.path, policy_pin=simplification.sha256,
        court=court.path, court_pin=court.sha256, measurements=measurement.path,
        measurements_pin=measurement.sha256, as_of=as_of,
    )
    economic = assess_paper_study(
        registry_path=registry, root_path=root.path, root_sha256=root.sha256,
        study_path=study.path, study_sha256=study.sha256, inputs_path=inputs,
        expected_chain_hash=expected_chain, as_of=as_of,
    )
    if economic.paired_economic is None:
        raise ValueError("unified missing economic endpoint")
    blockers = {
        "INDEPENDENT_CANDIDATE_BOUND_MEASUREMENT_CUSTODY_REQUIRED",
        "INDEPENDENT_PAPER_FINALIZATION_REQUIRED",
        "FORECAST_ARTIFACT_EXECUTION_BINDING_REQUIRED",
        "INDEPENDENT_AUTHORIZATION_REQUIRED",
    }
    blockers.update("SINGULARITY:"+v for v in singularity.blockers)
    blockers.update("ECONOMIC:"+v for v in economic.blockers)
    blockers.update("FIREWALL:"+v.name+":"+reason for v in firewall.dimensions
                    if v.status != "CHECKED" for reason in v.reasons)
    status = "REJECTED" if firewall.status == "REJECTED" else "WITHHELD"
    material = (manifest_pin, candidate, reference, firewall, singularity, economic,
                tuple(sorted(blockers)), status)
    return UnifiedQualification(*material, stable_hash(("unified-qualification-v1", material)))
