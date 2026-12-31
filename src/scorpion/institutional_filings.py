"""Point-in-time SEC filing research. Public holdings are NOT executed trades.

Only explicit, byte-pinned filing documents are parsed. CIK/accession and
acceptance clocks are supplied by an operator from EDGAR metadata, not proved
by the XML itself. No scraping, broker calls or data acquisition by default.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from typing import Any

from .execution_meta_labels import _fields
from .market_intelligence_assets import digest, integer
from .provenance import stable_hash

MAX_NS = 4_102_444_800_000_000_000
MAX_XML = 16 << 20
MAX_ROWS = 50_000
MAX_FILINGS = 2048
FORMS = frozenset({"13F-HR", "13F-HR/A", "SC 13D", "SC 13D/A", "SC 13G",
                   "SC 13G/A", "SCHEDULE 13D", "SCHEDULE 13D/A", "SCHEDULE 13G",
                   "SCHEDULE 13G/A", "4", "4/A"})


def text_id(value: object, pattern: str) -> str:
    if not isinstance(value, str) or re.fullmatch(pattern, value) is None:
        raise ValueError("invalid source identifier")
    return value


def cik(value: object) -> str:
    return text_id(value, r"[0-9]{10}")


def cusip(value: object) -> str:
    return text_id(value, r"[A-Z0-9*@#]{9}")


def iso_date(value: object) -> date:
    if not isinstance(value, str):
        raise ValueError("date required")
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("canonical date required")
    return parsed


def _xml(raw: bytes) -> ET.Element:
    # Require UTF-8 so UTF-16 markup cannot bypass the DTD check.
    if not 0 < len(raw) <= MAX_XML:
        raise ValueError("SEC XML byte bound")
    source = raw.decode("utf-8-sig")
    if re.search(r"<!\s*(DOCTYPE|ENTITY)", source, re.IGNORECASE):
        raise ValueError("DTD or entity declaration forbidden")
    root = ET.fromstring(source)
    # Drop namespace prefixes, but reject collisions at the point of extraction.
    for node in root.iter():
        node.tag = node.tag.rsplit("}", 1)[-1]
    return root


def _one(node: ET.Element, path: str, *, optional: bool = False) -> str | None:
    found = node.findall(path)
    if not found and optional:
        return None
    if len(found) != 1 or found[0].text is None or not found[0].text.strip():
        raise ValueError("SEC field absent or ambiguous")
    return found[0].text.strip()


def _number(value: str | None, *, fractional: bool = False) -> int:
    if value is None or not re.fullmatch(r"[0-9]{1,18}(?:\.[0-9]{1,6})?", value):
        raise ValueError("invalid SEC numeric")
    try:
        n = Decimal(value) * (10**6 if fractional else 1)
        if n != n.to_integral_value() or not 0 <= n <= 10**24:
            raise ValueError("SEC number out of bounds")
        return int(n)
    except InvalidOperation as exc:
        raise ValueError("invalid SEC number") from exc


@dataclass(frozen=True, slots=True)
class Holding:
    security: str
    kind: str
    quantity: int
    reported_value: int

    def __post_init__(self) -> None:
        cusip(self.security)
        if self.kind not in ("SH", "PRN", "CALL", "PUT"):
            raise ValueError("holding unit")
        integer(self.quantity, 0, 10**18)
        integer(self.reported_value, 0, 10**24)


def parse_13f(raw: bytes, *, value_unit: str) -> tuple[Holding, ...]:
    """Aggregate identical security/unit rows; no share/option/principal mixing."""
    if value_unit not in ("USD", "THOUSAND_USD"):
        raise ValueError("explicit reporting value unit required")
    root = _xml(raw)
    if root.tag != "informationTable":
        raise ValueError("13F information table root required")
    rows = root.findall("infoTable")
    if not rows or len(rows) > MAX_ROWS or len(rows) != len(root):
        raise ValueError("13F row bound or unexpected table contents")
    totals: dict[tuple[str, str], tuple[int, int]] = defaultdict(lambda: (0, 0))
    for row in rows:
        security = cusip(_one(row, "cusip"))
        units = _one(row, "shrsOrPrnAmt/sshPrnamtType")
        option = _one(row, "putCall", optional=True)
        if units not in ("SH", "PRN") or option not in (None, "Put", "Call"):
            raise ValueError("unsupported holding type")
        if option and units != "SH":
            raise ValueError("option holding unit mismatch")
        kind = option.upper() if option else units
        q = _number(_one(row, "shrsOrPrnAmt/sshPrnamt"))
        v = _number(_one(row, "value")) * (1000 if value_unit == "THOUSAND_USD" else 1)
        old_q, old_v = totals[(security, kind)]
        totals[(security, kind)] = (old_q+q, old_v+v)
    return tuple(Holding(key[0], key[1], q, v) for key, (q, v) in sorted(totals.items()))


def parse_form4(raw: bytes) -> dict[str, Any]:
    """Preserve issuer/owner CIKs and code P/S only; P/S may be private trades."""
    root = _xml(raw)
    if root.tag != "ownershipDocument":
        raise ValueError("ownership document expected")
    issuer = cik(_one(root, "issuer/issuerCik"))
    owners = sorted({cik(_one(owner, "reportingOwnerId/rptOwnerCik"))
                     for owner in root.findall("reportingOwner")})
    if not owners or len(owners) > 100:
        raise ValueError("form 4 owners")
    result: list[dict[str, Any]] = []
    omitted = 0
    for table, tag, kind in (("nonDerivativeTable", "nonDerivativeTransaction", "NONDERIVATIVE"),
                             ("derivativeTable", "derivativeTransaction", "DERIVATIVE")):
        for row in root.findall(f"{table}/{tag}"):
            if len(result)+omitted >= MAX_ROWS:
                raise ValueError("form 4 row bound")
            code = _one(row, "transactionCoding/transactionCode")
            if code not in ("P", "S"):
                omitted += 1
                continue
            direction = _one(row, "transactionAmounts/transactionAcquiredDisposedCode/value")
            if direction != ("A" if code == "P" else "D"):
                raise ValueError("form 4 transaction direction mismatch")
            price = _one(row, "transactionAmounts/transactionPricePerShare/value", optional=True)
            result.append({"kind": kind, "code": code,
                           "date": iso_date(_one(row, "transactionDate/value")).isoformat(),
                           "shares_micro": _number(_one(row, "transactionAmounts/"
                                                        "transactionShares/value"), fractional=True),
                           "price_micro": None if price is None else _number(price, fractional=True)})
    return {"issuer_cik": issuer, "owner_ciks": owners, "transactions": result,
            "excluded_rows": omitted, "open_market_only_verified": False}


@dataclass(frozen=True, slots=True)
class Filing:
    accession: str
    manager: str
    form: str
    period: str
    accepted_ns: int
    known_ns: int
    source_sha256: str
    completeness: str
    supersedes: str | None
    holdings: tuple[Holding, ...]

    def __post_init__(self) -> None:
        text_id(self.accession, r"[0-9]{10}-[0-9]{2}-[0-9]{6}")
        cik(self.manager)
        if self.form not in ("13F-HR", "13F-HR/A"):
            raise ValueError("13F holdings only")
        iso_date(self.period)
        integer(self.accepted_ns, 1, MAX_NS)
        integer(self.known_ns, self.accepted_ns, MAX_NS)
        digest(self.source_sha256)
        if self.completeness not in ("DECLARED_COMPLETE", "PARTIAL_OR_UNKNOWN"):
            raise ValueError("filing completeness")
        if (self.form == "13F-HR/A") != (self.supersedes is not None):
            raise ValueError("amendment must explicitly reference a predecessor")
        if self.supersedes is not None:
            text_id(self.supersedes, r"[0-9]{10}-[0-9]{2}-[0-9]{6}")
        if len(self.holdings) > MAX_ROWS or not self.holdings:
            raise ValueError("filing holdings bound")
        if len({(h.security, h.kind) for h in self.holdings}) != len(self.holdings):
            raise ValueError("duplicate normalized holding")


def filing_from_dict(row: dict[str, Any]) -> Filing:
    _fields(row, {"accession", "manager", "form", "period", "accepted_ns", "known_ns",
                  "source_sha256", "completeness", "supersedes", "holdings"})
    if not isinstance(row["holdings"], list):
        raise ValueError("filing holdings")
    return Filing(**{**row, "holdings": tuple(Holding(**h) for h in row["holdings"])})


def _ratio(n: int, d: int) -> dict[str, int] | None:
    if not d:
        return None
    fraction = Fraction(n, d)
    return {"numerator": fraction.numerator, "denominator": fraction.denominator}


def snapshots(filings: tuple[Filing, ...], *, as_of_ns: int) -> dict[str, Any]:
    """Point-in-time revisions. Partial filings never establish a complete portfolio."""
    integer(as_of_ns, 1, MAX_NS)
    if len(filings) > MAX_FILINGS or sum(len(f.holdings) for f in filings) > 200_000:
        raise ValueError("filing batch bound")
    if len({f.accession for f in filings}) != len(filings):
        raise ValueError("duplicate accession")
    if len({f.source_sha256 for f in filings}) != len(filings):
        raise ValueError("duplicate filing source")
    latest: dict[tuple[str, str], Filing] = {}
    for f in sorted(filings, key=lambda item: (item.known_ns, item.accepted_ns, item.accession)):
        if f.known_ns > as_of_ns:
            continue
        key = (f.manager, f.period)
        prior = latest.get(key)
        if prior is None:
            if f.supersedes is not None:
                raise ValueError("amendment missing visible predecessor")
        elif (f.supersedes != prior.accession or f.accepted_ns <= prior.accepted_ns
              or f.known_ns <= prior.known_ns):
            raise ValueError("conflicting or nonmonotonic revision")
        latest[key] = f
    by_manager: dict[str, list[Filing]] = defaultdict(list)
    for f in latest.values():
        by_manager[f.manager].append(f)
    managers = []
    for manager, history in sorted(by_manager.items()):
        ordered = sorted(history, key=lambda f: f.period)
        current = ordered[-1]
        prev = ordered[-2] if len(ordered) > 1 else None
        # SH only: reported values of option positions cannot be combined as shares.
        holdings = {h.security: h for h in current.holdings if h.kind == "SH"}
        total = sum(h.reported_value for h in holdings.values())
        complete = current.completeness == "DECLARED_COMPLETE"
        previous = {} if prev is None else {h.security: h for h in prev.holdings if h.kind == "SH"}
        # Do not label absent rows as sales/exits; corporate actions/omissions unknown.
        comparable = prev is not None and complete and prev.completeness == "DECLARED_COMPLETE"
        differences = [{"cusip": s, "reported_share_change": h.quantity-previous[s].quantity}
                       for s, h in sorted(holdings.items()) if comparable and s in previous]
        managers.append({"manager_cik": manager, "period": current.period,
                         "accession": current.accession, "known_ns": current.known_ns,
                         "source_sha256": current.source_sha256, "declared_complete": complete,
                         "reported_share_positions": len(holdings),
                         "value_hhi": _ratio(sum(h.reported_value**2 for h in holdings.values()),
                                             total**2) if complete else None,
                         "reported_changes_common_cusip_only": differences,
                         "newly_reported": (sorted(set(holdings)-set(previous))
                                            if comparable else None),
                         "no_longer_reported": (sorted(set(previous)-set(holdings))
                                               if comparable else None),
                         "trade_attribution_verified": False})
    return {"managers": managers, "visible_periods": len(latest), "as_of_ns": as_of_ns,
            "input_sha256": stable_hash(sorted((f for f in filings if f.known_ns <= as_of_ns),
                                               key=lambda f: f.accession)),
            "identifies_intraday_counterparty": False}


@dataclass(frozen=True, slots=True)
class OwnershipNotice:
    """Normalized, declared 13D/G ownership or Form 4 transaction evidence.

    A filing can have many reporting persons; explicit owner/issuer CIK pairs
    are required. Do not infer activists, acquisitions, or market aggressors.
    """
    accession: str
    form: str
    owner_cik: str
    issuer_cik: str
    accepted_ns: int
    known_ns: int
    source_sha256: str
    reported_pct_micro: int | None
    transaction_code: str | None
    transaction_shares_micro: int | None

    def __post_init__(self) -> None:
        text_id(self.accession, r"[0-9]{10}-[0-9]{2}-[0-9]{6}")
        cik(self.owner_cik)
        cik(self.issuer_cik)
        digest(self.source_sha256)
        integer(self.accepted_ns, 1, MAX_NS)
        integer(self.known_ns, self.accepted_ns, MAX_NS)
        if self.form not in FORMS or self.form.startswith("13F"):
            raise ValueError("ownership notice form")
        if self.form in ("4", "4/A"):
            if (self.reported_pct_micro is not None or self.transaction_code not in ("P", "S")
                    or self.transaction_shares_micro is None):
                raise ValueError("Form 4 notice semantics")
            integer(self.transaction_shares_micro, 1, 10**24)
        else:
            if self.transaction_code is not None or self.transaction_shares_micro is not None:
                raise ValueError("beneficial ownership is not a transaction")
            if self.reported_pct_micro is not None:
                integer(self.reported_pct_micro, 0, 100_000_000)


def ownership_history(rows: tuple[OwnershipNotice, ...], *, as_of_ns: int) -> list[dict[str, Any]]:
    """Retain visible notice history, including amendments; no invented latest position."""
    from dataclasses import asdict

    integer(as_of_ns, 1, MAX_NS)
    if len(rows) > 20_000 or len(set(rows)) != len(rows):
        raise ValueError("ownership notice bound or duplicate")
    return [{**asdict(row), "reported_ownership_only": row.form not in ("4", "4/A"),
             "open_market_only_verified": False, "intraday_counterparty_verified": False}
            for row in sorted(rows, key=lambda r: (r.known_ns, r.accession,
                                                   r.owner_cik, r.issuer_cik))
            if row.known_ns <= as_of_ns]
