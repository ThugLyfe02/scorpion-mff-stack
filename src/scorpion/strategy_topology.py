from __future__ import annotations

import json
import sqlite3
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


def _genes(raw: str) -> frozenset[tuple[str, str]]:
    value = json.loads(raw)
    return frozenset((str(key), str(item)) for key, item in value.items())


def strategy_similarity(
    path: str | Path,
    left_id: str,
    right_id: str,
    *,
    threshold: float = 0.8,
) -> StrategySimilarity:
    if not 0 <= threshold <= 1:
        raise ValueError("threshold must be in [0,1]")
    db = sqlite3.connect(str(path))
    db.row_factory = sqlite3.Row
    try:
        rows = []
        for strategy_id in (left_id, right_id):
            row = db.execute(
                "SELECT hypothesis_hash,mechanism_hash,genome_json "
                "FROM strategy_lineage WHERE strategy_id=?",
                (strategy_id,),
            ).fetchone()
            if row is None:
                raise KeyError(strategy_id)
            rows.append(row)
    finally:
        db.close()

    left_genes = _genes(str(rows[0]["genome_json"]))
    right_genes = _genes(str(rows[1]["genome_json"]))
    union = left_genes | right_genes
    jaccard = len(left_genes & right_genes) / len(union) if union else 1.0
    same_mechanism = str(rows[0]["mechanism_hash"]) == str(rows[1]["mechanism_hash"])
    same_hypothesis = str(rows[0]["hypothesis_hash"]) == str(rows[1]["hypothesis_hash"])
    equivalent = same_mechanism and (same_hypothesis or jaccard >= threshold)
    return StrategySimilarity(
        left_id,
        right_id,
        jaccard,
        same_mechanism,
        same_hypothesis,
        equivalent,
    )


def cemetery_collision(
    path: str | Path,
    candidate_id: str,
    *,
    threshold: float = 0.8,
) -> tuple[StrategySimilarity, ...]:
    db = sqlite3.connect(str(path))
    try:
        dead = [
            str(row[0])
            for row in db.execute(
                "SELECT strategy_id FROM alpha_cemetery ORDER BY strategy_id"
            ).fetchall()
        ]
    finally:
        db.close()

    collisions = []
    for strategy_id in dead:
        if strategy_id == candidate_id:
            continue
        similarity = strategy_similarity(
            path,
            candidate_id,
            strategy_id,
            threshold=threshold,
        )
        if similarity.economically_equivalent:
            collisions.append(similarity)
    return tuple(collisions)
