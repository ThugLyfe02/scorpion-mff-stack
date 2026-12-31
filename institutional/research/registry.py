"""One-use temporal holdout enrollment and content-addressed research compilation."""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import asdict
from pathlib import Path

from institutional.evidence import canonical, digest
from .contracts import sha

DDL = """
CREATE TABLE IF NOT EXISTS reservations (
 identity TEXT PRIMARY KEY, dataset TEXT NOT NULL, stream TEXT NOT NULL,
 start_ns INTEGER NOT NULL, end_ns INTEGER NOT NULL, plan TEXT NOT NULL,
 CHECK(start_ns<end_ns)
);
CREATE TABLE IF NOT EXISTS outcomes (
 identity TEXT PRIMARY KEY REFERENCES reservations(identity), payload TEXT NOT NULL, digest TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS reservation_no_update BEFORE UPDATE ON reservations
 BEGIN SELECT RAISE(ABORT,'immutable enrollment'); END;
CREATE TRIGGER IF NOT EXISTS reservation_no_delete BEFORE DELETE ON reservations
 BEGIN SELECT RAISE(ABORT,'immutable enrollment'); END;
CREATE TRIGGER IF NOT EXISTS outcome_no_update BEFORE UPDATE ON outcomes
 BEGIN SELECT RAISE(ABORT,'immutable outcome'); END;
CREATE TRIGGER IF NOT EXISTS outcome_no_delete BEFORE DELETE ON outcomes
 BEGIN SELECT RAISE(ABORT,'immutable outcome'); END;
"""


class Registry:
    """Local independent-custody boundary; not a distributed enrollment authority.

    Reservation happens before evaluation. A crashed run consumes its window;
    a new process cannot silently re-enroll the same dataset/stream/time.
    """
    def __init__(self, path):
        self.path = Path(path)
        with closing(self.connect()) as c, c:
            c.executescript(DDL)

    def connect(self):
        c = sqlite3.connect(self.path, timeout=10)
        c.execute("PRAGMA foreign_keys=ON")
        return c

    def reserve(self, capture_receipt, stream, protocol, candidates):
        if digest({k:v for k,v in capture_receipt.items() if k != "receipt"}) != sha(capture_receipt["receipt"]):
            raise ValueError("admission receipt mismatch")
        protocol.validate()
        plan = {"capture": capture_receipt["receipt"], "dataset": capture_receipt["dataset"],
                "stream": list(stream), "protocol": asdict(protocol),
                "candidate_registry": digest([asdict(c) for c in candidates])}
        identity = digest(plan)
        stream_id = canonical(list(stream))
        with closing(self.connect()) as c, c:
            c.execute("BEGIN IMMEDIATE")
            existing = c.execute(
                """SELECT identity FROM reservations WHERE dataset=? AND stream=?
                AND start_ns<? AND end_ns>?""",
                (plan["dataset"], stream_id, protocol.end_ns, protocol.split_ns)
            ).fetchone()
            if existing:
                raise PermissionError("holdout window already consumed; no reselection")
            c.execute("INSERT INTO reservations VALUES(?,?,?,?,?,?)",
                      (identity, plan["dataset"], stream_id, protocol.start_ns, protocol.end_ns, canonical(plan)))
        return identity

    def complete(self, identity, bundle):
        sha(identity)
        body = canonical(bundle)
        fingerprint = digest(bundle)
        with closing(self.connect()) as c, c:
            c.execute("BEGIN IMMEDIATE")
            if not c.execute("SELECT 1 FROM reservations WHERE identity=?", (identity,)).fetchone():
                raise PermissionError("missing holdout enrollment")
            c.execute("INSERT INTO outcomes VALUES(?,?,?)", (identity, body, fingerprint))
        return fingerprint

    def read(self, identity):
        sha(identity)
        with closing(self.connect()) as c:
            row = c.execute("SELECT payload,digest FROM outcomes WHERE identity=?", (identity,)).fetchone()
        if not row:
            raise KeyError("completed research not available")
        value = json.loads(row[0])
        if digest(value) != row[1]:
            raise RuntimeError("research artifact tampered")
        return value


def compile_bundle(*, enrollment, admission, tournament, dependency, risk, decay, examiner, gs_check=None, frontier=None):
    """Bind independent results to a research-only, content-addressed artifact."""
    sha(enrollment)
    components = {"admission": admission, "tournament": tournament, "dependency": dependency,
                  "risk": risk, "decay": decay, "examiner": examiner, "gs_check": gs_check}
    if frontier is not None: components["frontier"] = frontier
    for name, report in components.items():
        if report is None:
            continue
        if report.get("execution_authority") is not False:
            raise PermissionError(f"{name} exceeds research authority")
        proof = sha(report.get("receipt"))
        unsigned = {k: v for k,v in report.items() if k != "receipt"}
        if digest(unsigned) != proof:
            raise ValueError(f"{name} digest mismatch")
    bundle = {"schema": 1, "authority": "RESEARCH_ONLY", "enrollment": enrollment,
              "component_receipts": {k: v["receipt"] if v else None for k,v in components.items()},
              "components": components, "execution_authority": False, "promotion": "BLOCKED",
              "missing_qualification": ["external capture completeness", "independent prospective holdout",
                                      "external paper execution evidence", "operator/risk approval"]}
    bundle["receipt"] = digest(bundle)
    return bundle


def public_health(bundle):
    """Deliberately contains no symbols, values, dataset IDs, positions or trades."""
    if bundle.get("execution_authority") is not False or bundle.get("promotion") != "BLOCKED":
        raise PermissionError("invalid research-only boundary")
    body = {k:v for k,v in bundle.items() if k != "receipt"}
    if digest(body) != sha(bundle["receipt"]):
        raise ValueError("bundle digest mismatch")
    payload = {"schema": 1, "type": "institutional-research-health",
               "receipt": bundle["receipt"], "status": "RESEARCH_COMPLETE_NOT_QUALIFIED",
               "component_count": sum(v is not None for v in bundle["component_receipts"].values()),
               "execution_authority": False}
    payload["digest"] = digest(payload)
    return payload
