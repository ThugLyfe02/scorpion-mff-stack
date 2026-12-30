"""Portable authenticated metadata-only institutional health receipt (v1).

This file is shared verbatim with downstream consumers. No broker, vendor,
execution, arbitrary tools or network code. HMAC keys are transport-specific.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path

HEX = re.compile(r"[0-9a-f]{64}\Z")
ISSUER = "scorpion-mff-institutional"
STATUS = "RESEARCH_COMPLETE_NOT_QUALIFIED"
FIELDS = {"schema", "type", "receipt", "status", "component_count", "execution_authority", "digest"}
MAX_AGE_NS = 24*3600*1_000_000_000


def canonical(obj):
    return json.dumps(obj,sort_keys=True,separators=(",",":"),allow_nan=False)


def hash_object(obj):
    return hashlib.sha256(canonical(obj).encode()).hexdigest()


def is_hash(value):
    return isinstance(value,str) and HEX.fullmatch(value) is not None


def verify_payload(payload):
    if not isinstance(payload,dict) or set(payload)!=FIELDS:
        raise ValueError("unexpected health payload")
    if (type(payload["schema"]) is not int or payload["schema"]!=1
            or payload["type"]!="institutional-research-health" or payload["status"]!=STATUS
            or payload["execution_authority"] is not False
            or not is_hash(payload["receipt"]) or not is_hash(payload["digest"])
            or type(payload["component_count"]) is not int or not 1<=payload["component_count"]<=7):
        raise PermissionError("invalid metadata-only research contract")
    if hash_object({k:v for k,v in payload.items() if k!="digest"})!=payload["digest"]:
        raise ValueError("payload digest mismatch")
    return payload


def mac(body, key):
    if not isinstance(key,bytes) or len(key)<32:
        raise ValueError("transport key must contain at least 32 bytes")
    return hmac.new(key,canonical(body).encode(),hashlib.sha256).hexdigest()


def seal(payload, key, issued_ns):
    verify_payload(payload)
    if type(issued_ns) is not int or issued_ns<=0:
        raise ValueError("invalid issued timestamp")
    body={"issuer":ISSUER,"issued_ns":issued_ns,"payload":payload}
    return {**body,"mac":mac(body,key)}


def verify(envelope,key,now_ns,*,max_age_ns=MAX_AGE_NS):
    if not isinstance(envelope,dict) or set(envelope)!={"issuer","issued_ns","payload","mac"}:
        raise ValueError("unexpected health envelope")
    if envelope["issuer"]!=ISSUER or not is_hash(envelope["mac"]):
        raise PermissionError("unrecognized health issuer")
    body={k:v for k,v in envelope.items() if k!="mac"}
    if not hmac.compare_digest(mac(body,key),envelope["mac"]):
        raise PermissionError("receipt authentication failed")
    issued=envelope["issued_ns"]
    if (type(issued) is not int or type(now_ns) is not int or issued<=0 or now_ns<=0
            or type(max_age_ns) is not int or not 0<max_age_ns<=MAX_AGE_NS
            or issued>now_ns or now_ns-issued>max_age_ns):
        raise PermissionError("receipt outside freshness window")
    return verify_payload(envelope["payload"])


def admit(path,envelope,key,now_ns):
    """Authenticate, deduplicate and reject rollback within this consumer inbox."""
    payload=verify(envelope,key,now_ns)
    path=Path(path)
    if path.is_symlink():
        raise PermissionError("inbox symlink")
    with closing(sqlite3.connect(path,timeout=5)) as db,db:
        db.execute("""CREATE TABLE IF NOT EXISTS inbox (
          receipt TEXT PRIMARY KEY, issued_ns INTEGER NOT NULL, body TEXT NOT NULL)""")
        db.execute("BEGIN IMMEDIATE")
        known=db.execute("SELECT body FROM inbox WHERE receipt=?",(payload["receipt"],)).fetchone()
        if known:
            if known[0]!=canonical(payload):
                raise PermissionError("conflicting receipt content")
            return {"state":"duplicate","receipt":payload["receipt"],"execution_authority":False}
        last=db.execute("SELECT MAX(issued_ns) FROM inbox").fetchone()[0]
        if last is not None and envelope["issued_ns"]<=last:
            raise PermissionError("receipt rollback")
        db.execute("INSERT INTO inbox VALUES(?,?,?)",(payload["receipt"],envelope["issued_ns"],canonical(payload)))
    return {"state":"accepted","receipt":payload["receipt"],"status":STATUS,
            "component_count":payload["component_count"],"execution_authority":False}


def private_file(path,max_bytes):
    p=Path(path)
    if p.is_symlink() or not p.is_file() or p.stat().st_mode & 0o077 or p.stat().st_uid!=os.getuid():
        raise PermissionError("file must be private and operator-owned")
    with p.open("rb") as handle:
        data=handle.read(max_bytes+1)
    if len(data)>max_bytes:
        raise ValueError("file size bound")
    return data


def main():
    parser=argparse.ArgumentParser(description="Read-only research health inbox (no execution authority)")
    parser.add_argument("--envelope",required=True)
    parser.add_argument("--transport-key-file",required=True)
    parser.add_argument("--inbox",required=True)
    args=parser.parse_args()
    parent=Path(args.inbox).resolve().parent
    if not parent.is_dir() or parent.stat().st_uid!=os.getuid() or parent.stat().st_mode & 0o077:
        raise PermissionError("inbox directory must be operator-owned mode 0700")
    if any((p/".git").exists() for p in (parent,*parent.parents)):
        raise PermissionError("inbox must be outside git")
    key=private_file(args.transport_key_file,4096)
    envelope=json.loads(private_file(args.envelope,16_384))
    previous=os.umask(0o077)
    try:
        print(json.dumps(admit(args.inbox,envelope,key,time.time_ns()),sort_keys=True))
    finally:
        os.umask(previous)


if __name__=="__main__":
    main()
