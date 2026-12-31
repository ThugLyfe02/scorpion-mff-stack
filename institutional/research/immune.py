"""Evidence integrity checks and fail-closed quarantine recommendations."""
from __future__ import annotations
from .intelligence_memory import verify_report
from .frontier import seal
from .contracts import sha

def assess(bundle):
    verify_report(bundle)
    subject=sha(bundle["receipt"])
    components=bundle["components"]
    findings=[]
    if bundle.get("promotion")!="BLOCKED":findings.append("UNEXPECTED_PROMOTION_SCOPE")
    if set(components)!=set(bundle["component_receipts"]):findings.append("COMPONENT_SET_MISMATCH")
    for name,value in components.items():
        if value is None:
            if bundle["component_receipts"].get(name) is not None:findings.append("MISSING_COMPONENT:"+name)
            continue
        try:
            verify_report(value)
            if value["receipt"]!=bundle["component_receipts"].get(name):raise ValueError("receipt")
        except (ValueError,TypeError,KeyError,PermissionError):
            findings.append("COMPONENT_INTEGRITY:"+name)
    admission=components.get("admission") or {}
    if admission.get("explicit_gaps",0):findings.append("CAPTURE_GAPS")
    if admission.get("dataset")!="SYNTHETIC" and admission.get("raw_decode_equivalence_verified") is not True:
        findings.append("NATIVE_EQUIVALENCE_MISSING")
    if (components.get("examiner") or {}).get("passed") is not True:findings.append("ADVERSARIAL_EXAMINATION_FAILED")
    frontier=components.get("frontier")
    if frontier:
        for name in ("atlas","interactions","regime_liquidity"):
            item=frontier.get(name)
            if item is None:continue
            try:
                verify_report(item)
                if item.get("partition")!="TRAIN_ONLY":raise ValueError("partition")
            except (ValueError,TypeError,KeyError,PermissionError):findings.append("FRONTIER_INTEGRITY:"+name)
    return seal({"kind":"epistemic-immune-assessment","subject":subject,"findings":findings,
                 "recommendation":"QUARANTINE" if findings else "NO_LISTED_ANOMALY",
                 "independent_review_required":True,"external_completeness_verified":False})
