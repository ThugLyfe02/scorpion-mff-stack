"""Independent post-campaign evidence bridge: paper reconciliation -> RSI inbox.

No provider requests, orders, live promotion or self-signed qualification.
Separate authority, broker observer, independent reviewer and proposal keys.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import time
from institutional.evidence import digest
from .contracts import exact_keys,sha
from .custody import verify_envelope
from .broker_evidence import reconcile
from .compounding import LearningLedger,export_rsi
from .tournament import Candidate


def qualify(*,bundle,completion,authority_key,broker_export,broker_key,intents,account,
            review,review_key,candidate,registry,proposal_key,now_ns,max_age_ns):
    from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat
    keys=[k.public_bytes(Encoding.Raw,PublicFormat.Raw) for k in
          (authority_key,broker_key,review_key,proposal_key.public_key())]
    if len(set(keys))!=len(keys):
        raise PermissionError("independent custody roles require distinct keys")
    receipt=sha(bundle["receipt"])
    if digest({k:v for k,v in bundle.items() if k!="receipt"})!=receipt or bundle.get("execution_authority") is not False:
        raise ValueError("invalid sealed research bundle")
    if bundle.get("promotion")!="BLOCKED":
        raise PermissionError("unexpected promotion authority")
    ticket=verify_envelope(bundle["independent_enrollment_ticket"],authority_key,"research-enrollment")
    done=verify_envelope(completion,authority_key,"research-completion")
    if done["bundle"]!=receipt or done["nonce"]!=ticket["nonce"] or done["worker"]!=ticket["worker"]:
        raise PermissionError("independent custody completion mismatch")
    admission=bundle["components"]["admission"]
    if admission["dataset"]=="SYNTHETIC" or admission["raw_decode_equivalence_verified"] is not True:
        raise PermissionError("synthetic/non-native capture cannot qualify paper evidence")
    selected=bundle["components"]["tournament"]["selected"]
    if selected!=candidate.name or bundle["components"]["tournament"].get("selected_config")!=candidate.__dict__:
        raise PermissionError("candidate was not selected in sealed campaign")
    if bundle["components"]["examiner"]["passed"] is not True:
        raise PermissionError("adversarial verification failed")
    from .immune import assess
    immune=assess(bundle)
    if immune["findings"]:
        raise PermissionError("campaign withheld by epistemic immune checks")
    result=reconcile(intents,broker_export,broker_key,expected_account=account,expected_campaign=receipt,
                     now_ns=now_ns,max_age_ns=max_age_ns)
    if not result["fills"]:
        raise PermissionError("paper export has no authenticated fill evidence")
    verified=verify_envelope(review,review_key,"independent-research-review")
    if verified["receipt"]!=receipt or verified["candidate"]!=digest(candidate.__dict__) or verified["paper_reconciliation"]!=result["receipt"]:
        raise PermissionError("review is not bound to selected campaign/candidate")
    # The signed independent review attests prospective verification; its claim
    # is not a substitute for actual broker/capture evidence. Promotion stays blocked.
    from .execution_calibration import calibrate
    calibration=calibrate(intents,broker_export,broker_key,account=account,campaign=receipt,now_ns=now_ns,max_age_ns=max_age_ns)
    proposal=registry.propose(review,review_key,candidate,now_ns=now_ns,max_age_ns=max_age_ns)
    return {"epistemic_assessment":immune,"paper_calibration":calibration,"paper_reconciliation":result,"proposal":proposal,"signed_rsi_packet":export_rsi(proposal,proposal_key),
            "execution_authority":False,"promotion":"BLOCKED"}


def main():
    from .campaign import private_directory,scope_file,private_write
    from .admission import load_json
    from .health_contract import private_file
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey,Ed25519PublicKey
    import os
    p=argparse.ArgumentParser(description="Private independent research evidence closure")
    p.add_argument("--directory",required=True);p.add_argument("--plan",required=True)
    args=p.parse_args();root=private_directory(args.directory)
    cfg=load_json(scope_file(root,args.plan))
    exact_keys(cfg,{"bundle","completion","authority_public","broker_export","broker_public","intents","account",
                    "review","review_public","candidate","proposal_private","max_age_ns","output"})
    def load(name): return load_json(scope_file(root,cfg[name]))
    def pub(name): return Ed25519PublicKey.from_public_bytes(scope_file(root,cfg[name]).read_bytes())
    out=scope_file(root,cfg["output"])
    if out.exists(): raise FileExistsError("post-campaign output exists")
    os.umask(0o077)
    db=root/"learning.sqlite"
    if db.is_symlink(): raise PermissionError("learning registry symlink")
    result=qualify(bundle=load("bundle"),completion=load("completion"),authority_key=pub("authority_public"),
        broker_export=load("broker_export"),broker_key=pub("broker_public"),intents=load("intents"),account=cfg["account"],
        review=load("review"),review_key=pub("review_public"),candidate=Candidate(**cfg["candidate"]),
        registry=LearningLedger(db),proposal_key=Ed25519PrivateKey.from_private_bytes(private_file(scope_file(root,cfg["proposal_private"]),32)),
        now_ns=time.time_ns(),max_age_ns=cfg["max_age_ns"])
    private_write(out,result)
    print(json.dumps({"proposal_root":result["proposal"]["root"],"status":"RESEARCH_ONLY","execution_authority":False}))


if __name__=="__main__":main()
