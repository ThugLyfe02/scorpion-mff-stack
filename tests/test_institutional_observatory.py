from dataclasses import asdict, replace
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest

from scorpion.institutional_book import Book, BookEvent, replay
from scorpion.institutional_cross_asset import Observation, lag_diagnostic
from scorpion.institutional_dynamics import GreekScenario, Hawkes, ShortVolume, regime_alert
from scorpion.institutional_edgar import EdgarClient, recent
from scorpion.institutional_feed_adapter import (
    Publisher,
    mapping,
    normalize_databento_trade,
    normalize_opra,
)
from scorpion.institutional_filings import (
    Filing,
    Holding,
    OwnershipNotice,
    ownership_history,
    parse_13f,
    parse_form4,
    snapshots,
)
from scorpion.institutional_flow import Print, Quote, classify, metrics, sweep_candidates
from scorpion.institutional_observatory import analyze, default_policy, evidence_claim
from scorpion.microstructure import (
    AggressorSide,
    MarketEventKind,
    OptionMarketEvent,
    ns_from_datetime,
)
from scorpion.provenance import canonical_json, stable_hash

T = ns_from_datetime(datetime(2025, 6, 1, tzinfo=UTC))
S = 10**9
CIK = "0000000001"
ACC = "0000000001-25-000001"


def trade(identity: str = "p1", *, venue: str = "TRF", event: int = T,
          known: int = T+100, price: int = 101*S, size: int = 10_000,
          condition: str = "REGULAR") -> Print:
    return Print(identity, "XYZ", venue, event, known, price, size, condition)


def quote(*, event: int = T-100, known: int = T-10, bid: int = 99*S,
          ask: int = 101*S) -> Quote:
    return Quote("XYZ", event, known, bid, ask, 500, 500)


def classified(prints: tuple[Print, ...], quotes: tuple[Quote, ...]) -> tuple[Any, ...]:
    return classify(prints, quotes, venue_map={"TRF": "OFF_EXCHANGE", "LIT": "LIT",
                                                "A": "OPTION_EXCHANGE", "B": "OPTION_EXCHANGE"},
                    as_of_ns=T+5*S, max_quote_age_ns=S, max_report_delay_ns=S)


def test_quote_match_and_unknown_midpoint() -> None:
    rows = classified((trade(), trade("p2", price=100*S), trade("p3", venue="LIT")),
                      (quote(), quote(event=T+1, known=T+2, bid=100*S, ask=102*S)))
    assert rows[0].side == "BUY"
    assert rows[1].reason == "MIDPOINT_AMBIGUOUS"
    view = metrics(rows, as_of_ns=T+S, windows_ns=(2*S,), block_shares=10_000,
                   block_notional_usd=200_000)[0]
    assert view["off_to_lit_observed_ratio"] == {"numerator": 2, "denominator": 1}
    assert view["signed_volume_identification_bounds"] == [0, 20_000]
    assert view["buyer_identity"] is None


@pytest.mark.parametrize("mode", ["late_quote", "same_receipt", "conflicting", "stale"])
def test_temporal_abstention(mode: str) -> None:
    if mode == "late_quote":
        quotes = (quote(known=T+101),)
    elif mode == "same_receipt":
        quotes = (quote(known=T+100),)
    elif mode == "conflicting":
        quotes = (quote(), quote(known=T-9, bid=98*S))
    else:
        quotes = (quote(event=T-2*S, known=T-10),)
    assert classified((trade(),), quotes)[0].side == "UNKNOWN"


def test_corrections_not_double_counted_or_future_known() -> None:
    original = trade()
    revised = replace(original, revision=1, known_ns=T+2*S, size=20)
    cancelled = replace(revised, revision=2, known_ns=T+3*S, cancelled=True)
    rows = classify((original, revised, cancelled), (quote(),),
                    venue_map={"TRF": "OFF_EXCHANGE"}, as_of_ns=T+S,
                    max_quote_age_ns=S, max_report_delay_ns=S)
    assert len(rows) == 1 and rows[0].trade.size == 10_000
    rows = classified((original, revised), (quote(),))
    assert len(rows) == 1 and rows[0].reason == "CORRECTED_PRINT"
    assert classified((original, revised, cancelled), (quote(),)) == ()
    with pytest.raises(ValueError):
        classified((revised,), (quote(),))


def test_burst_never_proves_parent_or_hedge() -> None:
    rows = classified((trade(venue="A"), trade("p2", venue="B", condition="COMPLEX")), (quote(),))
    r = sweep_candidates(rows, interval_ns=1000, min_venues=2)[0]
    assert r["side_candidate"] == "UNKNOWN"
    assert r["common_parent_verified"] is False and r["hedge_status"] == "UNKNOWN"


def event(seq: int, action: str, order: str = "", side: str = "", price: int = 0,
          qty: int = 0) -> BookEvent:
    return BookEvent("VENUE", "XYZ", seq, T+seq, T+seq+100, action, order, side, price, qty)


def test_book_queue_replenishment_and_gap() -> None:
    book = Book(stream="VENUE", instrument="XYZ", replenishment_ns=100)
    rows = (event(1, "RESET"), event(2, "ADD", "a", "BID", 99, 10),
            event(3, "ADD", "b", "BID", 99, 5), event(4, "ADD", "c", "ASK", 101, 5))
    for e in rows:
        book.apply(e)
    assert book.ahead("b") == 10
    assert book.view()["book_state"] == "UNCROSSED"
    book.apply(event(5, "EXECUTE", "a", "BID", 99, 10))
    book.apply(event(6, "ADD", "d", "BID", 99, 10))
    assert book.view()["same_size_replenishment_candidates"] == 1
    assert book.view()["hidden_reserve_estimate"] is None
    with pytest.raises(ValueError):
        book.apply(event(8, "CANCEL", "b", "BID", 99, 5))
    with pytest.raises(ValueError):
        book.view()
    r = replay((*rows, event(6, "ADD", "d", "BID", 99, 10)), as_of_ns=T+1000,
               replenishment_ns=100)
    assert r[0]["book_state"] == "DISCONTINUITY_OR_INVALID_EVENT"


def test_book_reset_required_and_overfill() -> None:
    for rows in ((event(2, "ADD", "a", "BID", 99, 10),),
                 (event(1, "RESET"), event(2, "ADD", "a", "BID", 99, 10),
                  event(3, "EXECUTE", "a", "BID", 99, 11))):
        assert replay(rows, as_of_ns=T+1000, replenishment_ns=100)[0]["book_state"].startswith(
            "DISCONTINUITY")


def table(kind: str = "", size: int = 100) -> bytes:
    return (f'<informationTable xmlns="urn:test"><infoTable><cusip>123456789</cusip>'
            f'<value>123</value><shrsOrPrnAmt><sshPrnamt>{size}</sshPrnamt>'
            f'<sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt>{kind}'
            '</infoTable></informationTable>').encode()


def filing(**kwargs: Any) -> Filing:
    values = {"accession": ACC, "manager": CIK, "form": "13F-HR",
              "period": "2025-03-31", "accepted_ns": T-100, "known_ns": T,
              "source_sha256": "a"*64, "completeness": "DECLARED_COMPLETE",
              "supersedes": None, "holdings": (Holding("123456789", "SH", 100, 500),)}
    return Filing(**(values | kwargs))


def test_13f_units_and_amendments_asof() -> None:
    assert parse_13f(table(), value_unit="THOUSAND_USD")[0].reported_value == 123_000
    assert parse_13f(table("<putCall>Call</putCall>"), value_unit="USD")[0].kind == "CALL"
    first = filing()
    later = filing(accession="0000000001-25-000002", form="13F-HR/A",
                   accepted_ns=T+1, known_ns=T+2, supersedes=ACC,
                   source_sha256="b"*64, completeness="PARTIAL_OR_UNKNOWN")
    assert snapshots((first, later), as_of_ns=T)["managers"][0]["accession"] == ACC
    assert snapshots((first, later), as_of_ns=T+2)["managers"][0]["value_hhi"] is None
    with pytest.raises(ValueError):
        snapshots((later,), as_of_ns=T+2)


@pytest.mark.parametrize("raw", [b"<!DOCTYPE x [<!ENTITY a 'foo'>]><x>&a;</x>",
                                 b"<informationTable/>", b"<ownershipDocument/>"])
def test_parser_rejects_non_table(raw: bytes) -> None:
    with pytest.raises(ValueError):
        parse_13f(raw, value_unit="USD")


def test_form4_keeps_purchase_without_claiming_open_market() -> None:
    raw = b"""<ownershipDocument><issuer><issuerCik>0000000001</issuerCik></issuer>
    <reportingOwner><reportingOwnerId><rptOwnerCik>0000000002</rptOwnerCik>
    </reportingOwnerId></reportingOwner><nonDerivativeTable>
    <nonDerivativeTransaction><transactionDate><value>2025-05-30</value></transactionDate>
    <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
    <transactionAmounts><transactionShares><value>10.5</value></transactionShares>
    <transactionPricePerShare><value>100</value></transactionPricePerShare>
    <transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode>
    </transactionAmounts></nonDerivativeTransaction>
    <nonDerivativeTransaction><transactionCoding><transactionCode>F</transactionCode>
    </transactionCoding></nonDerivativeTransaction></nonDerivativeTable></ownershipDocument>"""
    r = parse_form4(raw)
    assert r["transactions"][0]["shares_micro"] == 10_500_000
    assert r["excluded_rows"] == 1 and r["open_market_only_verified"] is False


def test_edgar_metadata_and_strict_identity() -> None:
    raw = canonical_json({"cik": 1, "filings": {"recent": {
        "accessionNumber": [ACC], "form": ["SC 13D"], "reportDate": ["2025-05-31"],
        "acceptanceDateTime": ["2025-05-31T23:00:00Z"],
        "primaryDocument": ["primary.xml"]}}}).encode()
    assert recent(raw, manager=CIK, known_ns=T)[0]["accepted_ns"] == T-3600*S
    with pytest.raises(ValueError):
        recent(raw, manager="0000000002", known_ns=T)
    with pytest.raises(ValueError):
        EdgarClient("anonymous")
    client = EdgarClient("Scorpion contact@example.com")
    with pytest.raises(ValueError):
        client.document(CIK, ACC, "../evil")


def test_hawkes_stability_decay_and_time_guard() -> None:
    model = Hawkes(("A", "B"), (1.0, 1.0), ((0.1, 0.2), (0.3, 0.1)), ((1., 1.), (1., 1.)))
    expected = model.update("A", T)
    assert expected == (1.1, 1.3)
    assert model.report(T+S)["intensity_per_second"][0] < expected[0]
    with pytest.raises(ValueError):
        model.update("A", T)
    with pytest.raises(ValueError):
        Hawkes(("A",), (1.,), ((1.,),), ((1.,),))


def test_scenario_and_short_volume_boundaries() -> None:
    assert GreekScenario(1_000_000, 0, 0, 2_000_000, 0, 0).evaluate()[
        "hypothetical_hedge_shares"] == {"numerator": -2, "denominator": 1}
    short = ShortVolume("XYZ", "2025-05-31", T, T+1, 50, 5, 100)
    assert short.report(T) is None
    r = short.report(T+1)
    assert r is not None and r["short_interest"] is None
    assert regime_alert((0, 0, 10), center=0, allowance=1, threshold=8)["alert_indices"] == [2]


def test_end_to_end_pinned_observatory_and_frontier_claim() -> None:
    m = {"schema": "scorpion.institutional-observatory.v1", "authority": "RESEARCH_ONLY",
         "data_class": "SYNTHETIC", "venue_map": {"TRF": "OFF_EXCHANGE"},
         "prints": [asdict(trade())], "quotes": [asdict(quote())], "books": [],
         "filings": [asdict(filing())], "short_volume": [], "ownership_notices": [], "hawkes": None,
         "greek_scenarios": [], "regime_values": [{"known_ns": T+S*2, "value": 999}],
         "policy": default_policy(), "cross_asset": []}
    m["filings"][0]["holdings"] = list(m["filings"][0]["holdings"])
    r = analyze(m, as_of_ns=T+S, source_pin=stable_hash(m))
    assert r["visible_trade_count"] == 1 and len(r["named_filing_evidence"]["managers"]) == 1
    assert r["regime_diagnostics"]["observations"] == 0
    assert r["authorizes_orders"] is False and r["named_intraday_attribution_verified"] is False
    c = evidence_claim(r, feature_start_ns=T, leakage_group="a"*32)
    assert c["source_record_sha256"] == r["report_sha256"]
    with pytest.raises(ValueError):
        evidence_claim({**r, "authorizes_orders": True}, feature_start_ns=T, leakage_group="a"*32)


def test_databento_requires_local_knowledge_and_reviewed_condition() -> None:
    publishers = mapping((Publisher(1, "TRF", "OFF_EXCHANGE"),))
    row = {"action": "T", "flags": 0, "publisher_id": 1, "instrument_id": 9,
           "sequence": 10, "side": "B", "ts_event": T, "ts_recv": T+1,
           "price": 100*S, "size": 20}
    normalized = normalize_databento_trade(row, instrument="XYZ", identity="feed:1",
                                           publishers=publishers, known_ns=T+2)
    assert normalized.condition == "UNKNOWN" and normalized.known_ns == T+2
    with pytest.raises(ValueError):
        normalize_databento_trade(row, instrument="XYZ", identity="feed:1",
                                  publishers=publishers, known_ns=T)
    with pytest.raises(ValueError):
        normalize_databento_trade({**row, "flags": 1}, instrument="XYZ", identity="feed:1",
                                  publishers=publishers, known_ns=T+2)


def test_opra_bridge_without_invented_consolidated_quote() -> None:
    publishers = mapping((Publisher(1, "A", "OPTION_EXCHANGE"),))
    event = OptionMarketEvent("XYZ|CALL|100|2025-06-20", MarketEventKind.TRADE,
                              T, T+1, 1, 2, trade_price=Decimal("1.25"),
                              trade_size=5, aggressor_side=AggressorSide.BUY)
    normalized = normalize_opra(event, instrument="XYZ-C1", publishers=publishers,
                                known_ns=T+3, identity="p1", consolidated_quote_publisher=30)
    assert isinstance(normalized, Print) and normalized.price_nano == 1_250_000_000
    q = OptionMarketEvent("XYZ|CALL|100|2025-06-20", MarketEventKind.QUOTE,
                          T, T+1, 1, 2, bid=Decimal("1"), ask=Decimal("2"),
                          bid_size=50, ask_size=50)
    with pytest.raises(ValueError):
        normalize_opra(q, instrument="XYZ-C1", publishers=publishers,
                       known_ns=T+3, identity="q1", consolidated_quote_publisher=30)


def test_purged_lag_diagnostic_and_future_rows() -> None:
    lead = tuple(Observation(T+n*S, T+n*S+1, n) for n in range(100))
    lagged = tuple(Observation(T+(n+1)*S, T+(n+1)*S+1, n*2) for n in range(100))
    r = lag_diagnostic(lead, lagged, as_of_ns=T+99*S+2, split_ns=T+50*S,
                       interval_ns=S, lag_steps=1, embargo_ns=2*S)
    assert r["fit_correlation"] == 1.0 and r["holdout_correlation"] == 1.0
    assert r["purged"] > 0 and r["missing_or_late"] > 0
    assert r["causal_link_verified"] is False


def test_ownership_notice_is_not_trade_or_future_attribution() -> None:
    notice = OwnershipNotice(ACC, "SC 13D", CIK, "0000000002", T, T+1, "a"*64,
                             6_000_000, None, None)
    assert ownership_history((notice,), as_of_ns=T) == []
    assert ownership_history((notice,), as_of_ns=T+1)[0]["reported_ownership_only"] is True
    with pytest.raises(ValueError):
        replace(notice, transaction_code="P", transaction_shares_micro=20)
