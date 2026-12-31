"""Independent campaign receipts, immutable point-in-time memory and quarantine.

The ledger stores evidence references and compact reports, not vendor data or credentials.
Signatures attest review; they are not claims that the vendor signed the underlying data.
"""
from __future__ import annotations
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from institutional.evidence import canonical,digest
from .contracts import integer,sha,identifier,exact_keys,NS_MAX
from .custody import verify_envelope
from .frontier import seal

KINDS={"campaign","paper-calibration","quarantine","release"}


def verify_report(report):
    if report.get("execution_authority") is not False or digest({k:v for k,v in report.items() if k!="receipt"})!=sha(report.get("receipt")):
        raise PermissionError("invalid research report")


class Memory:
    """Single-writer SQLite hash chain with pinned independent review roles."""
    def __init__(self,path,keys):
        from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat
        self.path=Path(path)
        if self.path.is_symlink():raise PermissionError("memory symlink")
        if set(keys)!=KINDS:raise ValueError("explicit role keys required")
        raw={k:v.public_bytes(Encoding.Raw,PublicFormat.Raw).hex() for k,v in keys.items()}
        if len(set(raw.values()))!=len(raw):raise PermissionError("role independence required")
        self.keys=dict(keys)
        old=os.umask(0o077)
        try:
            with closing(self.connect()) as db,db:
                db.executescript("""
                CREATE TABLE IF NOT EXISTS config(id INTEGER PRIMARY KEY CHECK(id=1), keys TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS memory(seq INTEGER PRIMARY KEY, kind TEXT NOT NULL,
                    subject TEXT NOT NULL, known_ns INTEGER NOT NULL, evidence TEXT NOT NULL UNIQUE,
                    previous TEXT NOT NULL, root TEXT NOT NULL UNIQUE, body TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS memory_subject ON memory(subject,known_ns,seq);
                CREATE TRIGGER IF NOT EXISTS memory_no_update BEFORE UPDATE ON memory BEGIN SELECT RAISE(ABORT,'immutable'); END;
                CREATE TRIGGER IF NOT EXISTS memory_no_delete BEFORE DELETE ON memory BEGIN SELECT RAISE(ABORT,'immutable'); END;
                """)
                db.execute("INSERT OR IGNORE INTO config VALUES(1,?)",(digest(raw),))
                if db.execute("SELECT keys FROM config WHERE id=1").fetchone()[0]!=digest(raw):
                    raise PermissionError("memory key set changed")
        finally:os.umask(old)

    def connect(self):
        db=sqlite3.connect(self.path,timeout=10)
        db.execute("PRAGMA synchronous=FULL")
        return db

    def append(self,signed,report,*,now_ns,max_age_ns):
        kind=signed.get("purpose","").removeprefix("memory-")
        if kind not in KINDS:raise PermissionError("unknown memory role")
        p=verify_envelope(signed,self.keys[kind],"memory-"+kind)
        exact_keys(p,{"subject","evidence","observed_ns","disposition","previous_quarantine"})
        subject=sha(p["subject"]);evidence=sha(p["evidence"])
        integer(now_ns,1,NS_MAX);integer(max_age_ns,1,NS_MAX)
        integer(p["observed_ns"],max(1,now_ns-max_age_ns),now_ns)
        verify_report(report)
        if evidence!=report["receipt"]:raise PermissionError("review does not bind report")
        if len(canonical(report))>2_000_000:raise ValueError("memory report budget")
        if p["disposition"]!={"campaign":"OBSERVED","paper-calibration":"OBSERVED","quarantine":"QUARANTINED","release":"RELEASED"}[kind]:
            raise PermissionError("incorrect review disposition")
        if kind=="campaign" and (report.get("promotion")!="BLOCKED" or subject!=evidence):
            raise PermissionError("campaign scope")
        if kind=="paper-calibration" and (report.get("campaign")!=subject or report.get("kind")!="paper-calibration" or not report.get("fills")):
            raise PermissionError("calibration scope")
        if kind=="paper-calibration":
            sha(report["account_scope"]);sha(report["reconciliation"])
        if kind in {"quarantine","release"} and report.get("subject")!=subject:
            raise PermissionError("quarantine subject mismatch")
        with closing(self.connect()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            last=db.execute("SELECT seq,known_ns,root FROM memory ORDER BY seq DESC LIMIT 1").fetchone()
            seq,known,prev=(last[0]+1,last[1],last[2]) if last else (1,0,"0"*64)
            if now_ns<known:raise ValueError("knowledge clock regression")
            status=db.execute("SELECT kind,evidence FROM memory WHERE subject=? AND kind IN ('quarantine','release') ORDER BY seq DESC LIMIT 1",(subject,)).fetchone()
            if kind=="release":
                if not status or status[0]!="quarantine" or sha(p["previous_quarantine"])!=status[1]:
                    raise PermissionError("release must bind current quarantine")
            elif p["previous_quarantine"] is not None:raise ValueError("unexpected quarantine link")
            if kind in {"campaign","paper-calibration"} and status and status[0]=="quarantine":
                raise PermissionError("subject quarantined")
            if kind=="paper-calibration" and not db.execute("SELECT 1 FROM memory WHERE subject=? AND kind='campaign'",(subject,)).fetchone():
                raise PermissionError("campaign must be reviewed first")
            body={"seq":seq,"known_ns":now_ns,"kind":kind,"subject":subject,"evidence":evidence,
                  "previous":prev,"signed_review":signed,"report":report}
            root=digest(body)
            db.execute("INSERT INTO memory VALUES(?,?,?,?,?,?,?,?)",(seq,kind,subject,now_ns,evidence,prev,root,canonical(body)))
        return seal({"sequence":seq,"root":root,"subject":subject,"kind":kind})

    def audit(self,*,expected_root=None):
        previous="0"*64;count=0;known=0
        with closing(self.connect()) as db:
            for seq,kind,subject,when,evidence,prev,root,raw in db.execute("SELECT * FROM memory ORDER BY seq"):
                count+=1;body=json.loads(raw)
                if (seq!=count or prev!=previous or when<known or digest(body)!=root or
                    (seq,kind,subject,when,evidence,prev)!=tuple(body[k] for k in ("seq","kind","subject","known_ns","evidence","previous"))):
                    raise RuntimeError("memory chain corrupt")
                verify_report(body["report"])
                p=verify_envelope(body["signed_review"],self.keys[kind],"memory-"+kind)
                if p["subject"]!=subject or p["evidence"]!=evidence or body["report"]["receipt"]!=evidence:
                    raise RuntimeError("memory evidence mismatch")
                previous=root;known=when
        if expected_root is not None and previous!=sha(expected_root):raise RuntimeError("externally pinned head mismatch")
        return seal({"records":count,"root":previous,"external_head_checked":expected_root is not None})

    def snapshot(self,subject,cutoff_ns):
        sha(subject);integer(cutoff_ns,1,NS_MAX)
        # One read snapshot; never leak records admitted after cutoff.
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            records=db.execute("SELECT kind,evidence,root FROM memory WHERE subject=? AND known_ns<=? ORDER BY seq",
                               (subject,cutoff_ns)).fetchall()
        status="UNREVIEWED";evidence=[]
        for kind,proof,root in records:
            if kind=="campaign":status="OBSERVED"
            elif kind=="quarantine":status="QUARANTINED"
            elif kind=="release":status="OBSERVED" if any(x[0]=="campaign" for x in evidence) else "UNREVIEWED"
            evidence.append([kind,proof,root])
        return seal({"subject":subject,"cutoff_ns":cutoff_ns,"status":status,
                     "evidence":evidence if status=="OBSERVED" else [],"history_root":digest(evidence)})


def main():
    """Private operator entry point; key files and detailed reports never leave scope."""
    import argparse,time
    from .campaign import private_directory,scope_file,private_write
    from .admission import load_json
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--directory",required=True);p.add_argument("--keys",required=True)
    sub=p.add_subparsers(dest="action",required=True)
    a=sub.add_parser("append");a.add_argument("--review",required=True);a.add_argument("--report",required=True)
    a.add_argument("--max-age-ns",type=int,required=True)
    s=sub.add_parser("snapshot");s.add_argument("--subject",required=True);s.add_argument("--cutoff-ns",type=int,required=True)
    s.add_argument("--output",required=True)
    au=sub.add_parser("audit");au.add_argument("--expected-root")
    args=p.parse_args();root=private_directory(args.directory)
    config=load_json(scope_file(root,args.keys))
    exact_keys(config,KINDS)
    keys={k:Ed25519PublicKey.from_public_bytes(scope_file(root,v).read_bytes()) for k,v in config.items()}
    memory=Memory(scope_file(root,"institutional-memory.sqlite"),keys)
    if args.action=="append":
        from .contracts import file_bytes
        report=json.loads(file_bytes(scope_file(root,args.report),2_000_000))
        result=memory.append(load_json(scope_file(root,args.review)),report,now_ns=time.time_ns(),max_age_ns=args.max_age_ns)
    elif args.action=="snapshot":
        result=memory.snapshot(args.subject,args.cutoff_ns)
        private_write(scope_file(root,args.output),result)
        result={"receipt":result["receipt"],"status":result["status"],"execution_authority":False}
    else:result=memory.audit(expected_root=args.expected_root)
    print(json.dumps(result,sort_keys=True))


if __name__=="__main__":main()
