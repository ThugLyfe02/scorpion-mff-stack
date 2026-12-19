"""Preregistered shadow prediction and outcome scoring with immutable denominators."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from statistics import mean

from .ledger import DatasetIdentity, Event, IntegrityError, Lake, digest, utc


@dataclass(frozen=True, slots=True)
class Prediction:
    opportunity_id: str
    subject: str
    model: str
    probability: float
    expected_edge_bps: float
    disposition: str
    reason: str
    horizon_seconds: int
    identity: DatasetIdentity

    def validate(self) -> None:
        if not all((self.opportunity_id, self.subject, self.model, self.reason)):
            raise ValueError("missing prediction identifier or reason")
        if not math.isfinite(self.probability) or not 0 <= self.probability <= 1:
            raise ValueError("invalid probability")
        if not math.isfinite(self.expected_edge_bps) or self.horizon_seconds <= 0:
            raise ValueError("invalid prediction horizon or edge")
        if self.disposition not in {"SHADOW", "ABSTAIN", "REJECT"}:
            raise ValueError("no execution disposition permitted")
        self.identity.key()


def preregister(lake: Lake, prediction: Prediction, *, now: datetime | None = None) -> str:
    prediction.validate()
    stamp = utc(now or datetime.now(UTC))
    existing = [
        r
        for r in lake.records(kind="PREDICTION")
        if r.body["source_id"] == prediction.opportunity_id + ":" + prediction.model
    ]
    if existing:
        if existing[0].body["payload"]["prediction"] != asdict(prediction):
            raise IntegrityError("cannot change preregistered prediction")
        return existing[0].event_id
    snap = lake.snapshot(prediction.subject, stamp)
    quotes = [lake.get(i) for i in snap.event_ids if lake.get(i).body["kind"] == "QUOTE"]
    if not quotes:
        raise IntegrityError("no observed decision-time quote")
    opening = max(quotes, key=lambda rec: (rec.body["occurred"], rec.seq))
    if datetime.fromisoformat(stamp) - datetime.fromisoformat(opening.body["occurred"]) > timedelta(
        seconds=5
    ):
        raise IntegrityError("stale opening quote")
    event = Event(
        "PREDICTION",
        "campaign",
        prediction.opportunity_id + ":" + prediction.model,
        prediction.subject,
        stamp,
        stamp,
        "OBSERVED",
        {
            "prediction": asdict(prediction),
            "snapshot": asdict(snap),
            "opening_quote": opening.event_id,
            "identity": prediction.identity.key(),
            "due": utc(datetime.fromisoformat(stamp) + timedelta(seconds=prediction.horizon_seconds)),
        },
    )
    return lake.append([event], now=datetime.fromisoformat(stamp))[0]


def settle(
    lake: Lake,
    prediction_id: str,
    opening_id: str,
    closing_id: str,
    *,
    now: datetime | None = None,
) -> str:
    """Score a fixed-horizon observed quote-mid benchmark, never a claimed actual fill."""
    pred = lake.get(prediction_id)
    opening = lake.get(opening_id)
    closing = lake.get(closing_id)
    data = pred.body["payload"]
    if pred.body["kind"] != "PREDICTION":
        raise ValueError("not a prediction")
    if opening_id != data["opening_quote"]:
        raise IntegrityError("opening quote was not in decision snapshot")
    for rec in (opening, closing):
        if (
            rec.body["kind"] != "QUOTE"
            or rec.body["provenance"] != "OBSERVED"
            or rec.body["subject"] != pred.body["subject"]
        ):
            raise IntegrityError("outcome requires matched observed quote")
    if closing.body["occurred"] < data["due"]:
        raise IntegrityError("horizon has not matured")
    if datetime.fromisoformat(closing.body["occurred"]) > (
        datetime.fromisoformat(data["due"]) + timedelta(seconds=5)
    ):
        raise IntegrityError("outcome quote is too distant from fixed horizon")
    stamp = utc(now or datetime.now(UTC))
    if closing.ingested > stamp:
        raise IntegrityError("outcome was not yet ingested")
    eligible = [
        r
        for r in lake.records(kind="QUOTE")
        if r.body["subject"] == pred.body["subject"]
        and r.body["provenance"] == "OBSERVED"
        and data["due"] <= r.body["occurred"]
        and r.ingested <= stamp
        and r.body["source"] == opening.body["source"]
    ]
    # Select the first *received* eligible quote, not retrospectively the best quote.
    if not eligible or min(eligible, key=lambda r: r.seq).event_id != closing_id:
        raise IntegrityError("closing quote violates precommitted source/first-arrival rule")

    def midpoint(record: dict[str, float]) -> float:
        bid, ask = float(record["bid"]), float(record["ask"])
        if not math.isfinite(bid + ask) or not 0 < bid <= ask:
            raise ValueError("invalid quote")
        return (bid + ask) / 2

    start, end = midpoint(opening.body["payload"]), midpoint(closing.body["payload"])
    movement = 10000 * (end / start - 1)
    chance = float(data["prediction"]["probability"])
    label = movement > 0
    result = {
        "prediction_id": prediction_id,
        "open_quote": opening_id,
        "close_quote": closing_id,
        "benchmark": "OBSERVED_MID_MOVEMENT_NOT_PNL",
        "movement_bps": movement,
        "label": label,
        "brier": (chance - int(label)) ** 2,
        "disposition": data["prediction"]["disposition"],
    }
    existing = [r for r in lake.records(kind="OUTCOME") if r.body["source_id"] == prediction_id]
    if existing:
        if existing[0].body["payload"] != result:
            raise IntegrityError("outcome already sealed")
        return existing[0].event_id
    return lake.append(
        [
            Event(
                "OUTCOME",
                "campaign",
                prediction_id,
                pred.body["subject"],
                closing.body["occurred"],
                stamp,
                "OBSERVED",
                result,
            )
        ],
        now=datetime.fromisoformat(stamp),
    )[0]


def campaign_summary(lake: Lake, *, through: int | None = None) -> dict[str, object]:
    preds = tuple(
        r for r in lake.records(kind="PREDICTION", through=through) if r.body["source"] == "campaign"
    )
    outcomes = tuple(
        r for r in lake.records(kind="OUTCOME", through=through) if r.body["source"] == "campaign"
    )
    ids = {p.event_id for p in preds}
    scored = [r.body["payload"] for r in outcomes if r.body["payload"]["prediction_id"] in ids]
    dispositions: dict[str, int] = {}
    for rec in preds:
        state = str(rec.body["payload"]["prediction"]["disposition"])
        dispositions[state] = dispositions.get(state, 0) + 1
    return {
        "preregistered": len(preds),
        "scored": len(scored),
        "unscored": len(preds) - len(scored),
        "dispositions": dispositions,
        "brier": mean(float(x["brier"]) for x in scored) if scored else None,
        "outcome_fingerprint": digest([r.event_id for r in outcomes]),
        "performance_scope": "SHADOW_DIRECTIONAL_BENCHMARK_NOT_BROKER_PNL",
        "execution_authority": False,
    }
