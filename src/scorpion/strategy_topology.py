from __future__ import annotations
import json, sqlite3
from dataclasses import dataclass
from pathlib import Path

@dataclass(frozen=True, slots=True)
class StrategySimilarity:
    left_id: str
    right_id: str
    gene_jaccard: float
    same_mechanism: bool
    same_hypothesis: bool
    economically_equivalent: bool

def _genes(raw: str) -> frozenset[tuple[str,str]]:
    value=json.loads(raw)
    return frozenset((str(k),str(v)) for k,v in value.items())

def strategy_similarity(path: str | Path, left_id: str, right_id: str, *, threshold: float=.8) -> StrategySimilarity:
    if not 0 <= threshold <= 1: raise ValueError("threshold must be in [0,1]")
    db=sqlite3.connect(str(path)); db.row_factory=sqlite3.Row
    try:
        rows=[]
        for sid in (left_id,right_id):
            r=db.execute("SELECT hypothesis_hash,mechanism_hash,genome_json FROM strategy_lineage WHERE strategy_id=?",(sid,)).fetchone()
            if r is None: raise KeyError(sid)
            rows.append(r)
    finally: db.close()
    a,b=_genes(str(rows[0]["genome_json"])),_genes(str(rows[1]["genome_json"]))
    union=a|b; j=len(a&b)/len(union) if union else 1.0
    sm=str(rows[0]["mechanism_hash"])==str(rows[1]["mechanism_hash"])
    sh=str(rows[0]["hypothesis_hash"])==str(rows[1]["hypothesis_hash"])
    return StrategySimilarity(left_id,right_id,j,sm,sh,sm and (sh or j>=threshold))

def cemetery_collision(path: str | Path, candidate_id: str, *, threshold: float=.8) -> tuple[StrategySimilarity,...]:
    db=sqlite3.connect(str(path))
    try: dead=[str(r[0]) for r in db.execute("SELECT strategy_id FROM alpha_cemetery ORDER BY strategy_id").fetchall()]
    finally: db.close()
    return tuple(x for sid in dead if sid!=candidate_id and (x:=strategy_similarity(path,candidate_id,sid,threshold=threshold)).economically_equivalent)
