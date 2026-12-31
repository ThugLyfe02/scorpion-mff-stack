"""Evidence-driven, bounded proposal ledger for RSI; never automatic promotion."""
from __future__ import annotations
import json
import sqlite3
from contextlib import closing
from institutional.evidence import canonical,digest
from .custody import verify_envelope
from .contracts import exact_keys,integer,sha,NS_MAX
from .tournament import Candidate


class LearningLedger:
    """Consume each independently signed research outcome once; append descendants."""
    def __init__(self,path):
        self.path=path
        with closing(self.connect()) as db,db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS learning (
              seq INTEGER PRIMARY KEY, evidence TEXT UNIQUE NOT NULL, parent TEXT NOT NULL,
              proposal TEXT NOT NULL, root TEXT UNIQUE NOT NULL);
            CREATE TRIGGER IF NOT EXISTS learning_no_update BEFORE UPDATE ON learning BEGIN SELECT RAISE(ABORT,'immutable learning'); END;
            CREATE TRIGGER IF NOT EXISTS learning_no_delete BEFORE DELETE ON learning BEGIN SELECT RAISE(ABORT,'immutable learning'); END;
            """)
    def connect(self): return sqlite3.connect(self.path,timeout=10)

    def propose(self,signed_review,public_key,candidate,*,now_ns,max_age_ns):
        p=verify_envelope(signed_review,public_key,"independent-research-review")
        exact_keys(p,{"receipt","candidate","observed_ns","prospective_verified","paper_reconciled",
                      "disposition","execution_authority","paper_reconciliation"})
        sha(p["receipt"]);sha(p["paper_reconciliation"])
        candidate.validate()
        if digest(candidate.__dict__)!=p["candidate"]:
            raise ValueError("review/candidate identity mismatch")
        integer(now_ns,1,NS_MAX);integer(max_age_ns,1,NS_MAX)
        integer(p["observed_ns"],max(1,now_ns-max_age_ns),now_ns)
        if p["prospective_verified"] is not True or p["paper_reconciled"] is not True or p["execution_authority"] is not False:
            raise PermissionError("insufficient independent review evidence")
        if p["disposition"] not in {"RESEARCH_MORE","REJECT"}:
            raise PermissionError("promotion is not a learning output")
        # A fixed, bounded mutation neighborhood, no code generation or live parameters.
        children=[]
        if p["disposition"]=="RESEARCH_MORE" and candidate.family in {"momentum","reversion"}:
            for lookback,threshold in ((max(1,candidate.lookback-1),candidate.threshold_bps),
                                       (min(100,candidate.lookback+1),candidate.threshold_bps),
                                       (candidate.lookback,min(10000,candidate.threshold_bps*1.25+1))):
                if (lookback,threshold)==(candidate.lookback,candidate.threshold_bps): continue
                name="rsi-"+digest([p["receipt"],lookback,threshold])[:20]
                children.append(Candidate(name,lookback,threshold,candidate.family).validate().__dict__)
        with closing(self.connect()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM learning WHERE evidence=?",(p["receipt"],)).fetchone():
                raise PermissionError("review evidence already consumed")
            previous=db.execute("SELECT seq,root FROM learning ORDER BY seq DESC LIMIT 1").fetchone()
            seq,root=(previous[0]+1,previous[1]) if previous else (1,"0"*64)
            report={"sequence":seq,"previous":root,"evidence":p["receipt"],"children":children,
                    "status":"PROPOSED_RESEARCH_ONLY","fresh_holdout_required":True,
                    "execution_authority":False}
            fingerprint=digest(report)
            db.execute("INSERT INTO learning VALUES(?,?,?,?,?)",(seq,p["receipt"],root,canonical(report),fingerprint))
        return {**report,"root":fingerprint}

    def audit(self):
        previous="0"*64
        count=0
        with closing(self.connect()) as db:
            for seq,evidence,parent,raw,root in db.execute("SELECT * FROM learning ORDER BY seq"):
                count+=1;value=json.loads(raw)
                if seq!=count or parent!=previous or value["previous"]!=parent or value["evidence"]!=evidence or digest(value)!=root:
                    raise RuntimeError("learning chain corrupt")
                previous=root
        return {"records":count,"root":previous,"execution_authority":False}


def export_rsi(report,private_key):
    """RSI trust.py-compatible detached packet, only immutable research proposals."""
    unsigned={k:v for k,v in report.items() if k!="root"}
    if digest(unsigned)!=report.get("root") or report.get("execution_authority") is not False or report.get("fresh_holdout_required") is not True:
        raise PermissionError("invalid research proposal")
    packet={"role":"scorpion-institutional-research-proposal","version":1,"body":report}
    return {**packet,"signature":private_key.sign(canonical(packet).encode()).hex()}
