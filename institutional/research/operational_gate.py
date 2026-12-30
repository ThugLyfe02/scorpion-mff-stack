"""Independent, time-bounded operational attestations; never grants trading authority."""
from __future__ import annotations
from institutional.evidence import digest
from .contracts import exact_keys,identifier,sha,integer,NS_MAX
from .custody import verify_envelope

REQUIRED=("data-entitlement","native-capture","authority-mtls","paper-account",
          "paper-fill-reconciliation","storage-license","marquee-entitlement","risk-calibration")


def evaluate(attestations, role_keys, *, deployment, now_ns):
    from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat
    identifier(deployment);integer(now_ns,1,NS_MAX)
    if set(role_keys)!=set(REQUIRED):raise ValueError("explicit role key per control required")
    raw=[k.public_bytes(Encoding.Raw,PublicFormat.Raw) for k in role_keys.values()]
    if len(set(raw))!=len(raw):raise PermissionError("independent role custody required")
    if set(attestations)-set(REQUIRED):raise ValueError("unknown control")
    statuses={}
    for role in REQUIRED:
        if role not in attestations:
            statuses[role]="MISSING";continue
        p=verify_envelope(attestations[role],role_keys[role],f"operational-{role}")
        exact_keys(p,{"deployment","control","evidence","issued_ns","expires_ns","disposition"})
        if p["deployment"]!=deployment or p["control"]!=role:raise PermissionError("attestation scope")
        sha(p["evidence"]);integer(p["issued_ns"],1,now_ns)
        integer(p["expires_ns"],p["issued_ns"]+1,min(NS_MAX,p["issued_ns"]+30*86400*10**9))
        if p["disposition"] not in {"VERIFIED","WITHHELD"}:raise ValueError("disposition")
        statuses[role]="EXPIRED" if p["expires_ns"]<=now_ns else p["disposition"]
    report={"deployment":deployment,"as_of_ns":now_ns,"controls":statuses,
            "attestation_root":digest(attestations),"all_attestations_current":all(v=="VERIFIED" for v in statuses.values()),
            "independent_evidence_contents_verified":False,"execution_authority":False}
    report["receipt"]=digest(report)
    return report
