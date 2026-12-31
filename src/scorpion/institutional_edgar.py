"""Bounded, opt-in, public SEC EDGAR submissions and document acquisition.

One serial client per process; coordinate rate across deployed workers/IPs.
No arbitrary host/URL, automatic redirects, recursion, crawling, or paid feeds.
The caller explicitly selects a CIK, accession and document; retain raw bytes.
"""
from __future__ import annotations

import argparse
import hashlib
import re
import time
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from typing import Any

from .execution_meta_labels import _unique_json
from .institutional_filings import FORMS, MAX_XML, cik, iso_date, text_id
from .microstructure import ns_from_datetime
from .paper_artifact_io import publish_private_artifact
from .provenance import canonical_json

MAX_SUBMISSIONS = 8 << 20


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str,
                         headers: Any, newurl: str) -> None:
        return None


class EdgarClient:
    def __init__(self, user_agent: str) -> None:
        if (len(user_agent) > 200 or not user_agent.isascii()
                or not re.fullmatch(r"[ -~]+ [^ @]+@[^ @]+\.[^ @]+", user_agent)):
            raise ValueError("SEC user agent must identify organization and contact email")
        self._user_agent = user_agent
        self._lock = Lock()
        self._last = 0.0
        self._opener = urllib.request.build_opener(_NoRedirect())

    def _get(self, url: str, maximum: int) -> tuple[bytes, int]:
        with self._lock:
            time.sleep(max(0.0, 0.25-(time.monotonic()-self._last)))
            self._last = time.monotonic()
            req = urllib.request.Request(url, headers={"User-Agent": self._user_agent,
                                                       "Accept-Encoding": "identity"})
            with self._opener.open(req, timeout=20) as response:
                if response.status != 200 or response.geturl() != url:
                    raise ValueError("unexpected SEC response")
                data = response.read(maximum+1)
                known = time.time_ns()
            if not 0 < len(data) <= maximum:
                raise ValueError("SEC response size")
            return data, known

    def submissions(self, manager: str) -> tuple[bytes, int]:
        return self._get("https://data.sec.gov/submissions/CIK"+cik(manager)+".json",
                         MAX_SUBMISSIONS)

    def document(self, manager: str, accession: str, filename: str) -> tuple[bytes, int]:
        name = text_id(filename, r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,127}")
        acc = text_id(accession, r"[0-9]{10}-[0-9]{2}-[0-9]{6}")
        path = f"/Archives/edgar/data/{int(cik(manager))}/{acc.replace('-', '')}/{name}"
        return self._get("https://www.sec.gov"+path, MAX_XML)


def recent(raw: bytes, *, manager: str, known_ns: int) -> list[dict[str, Any]]:
    """Parse exact accepted timestamps, not filing date or quarter-end fallback."""
    data: dict[str, Any] = _unique_json(raw)
    expected = cik(manager)
    if str(data["cik"]).zfill(10) != expected:
        raise ValueError("SEC submissions CIK mismatch")
    rows = data["filings"]["recent"]
    columns = ("accessionNumber", "form", "reportDate", "acceptanceDateTime", "primaryDocument")
    if any(not isinstance(rows[col], list) for col in columns):
        raise ValueError("SEC submissions columns")
    n = len(rows["form"])
    if n > 20_000 or any(len(rows[col]) != n for col in columns):
        raise ValueError("SEC submissions column length")
    result = []
    seen = set()
    for acc, form, period, acceptance, doc in zip(*(rows[col] for col in columns), strict=True):
        if form not in FORMS:
            continue
        acc = text_id(acc, r"[0-9]{10}-[0-9]{2}-[0-9]{6}")
        if acc in seen:
            raise ValueError("duplicate accession")
        seen.add(acc)
        accepted = datetime.fromisoformat(acceptance.replace("Z", "+00:00"))
        if accepted.utcoffset() is None:
            raise ValueError("SEC acceptance timezone required")
        accepted_ns = ns_from_datetime(accepted)
        if not 0 < accepted_ns <= known_ns:
            raise ValueError("SEC acceptance after receipt")
        result.append({"accession": acc, "manager": expected, "form": form,
                       "period": iso_date(period).isoformat() if period else None,
                       "accepted_ns": accepted_ns, "known_ns": known_ns,
                       "primary_document": text_id(doc, r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,127}"
                                                   r"(?:/[A-Za-z0-9_-][A-Za-z0-9._-]{0,127})?"),
                       "metadata_sha256": hashlib.sha256(raw).hexdigest(),
                       "named_filer_only": True})
    return result


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--user-agent", required=True)
    p.add_argument("--cik", required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--accession")
    p.add_argument("--document")
    args = p.parse_args()
    try:
        client = EdgarClient(args.user_agent)
        result: dict[str, object]
        if args.accession is None and args.document is None:
            raw, known = client.submissions(args.cik)
            rows = recent(raw, manager=args.cik, known_ns=known)
            result = {"filings": len(rows)}
        elif args.accession and args.document:
            raw, known = client.document(args.cik, args.accession, args.document)
            result = {"filings": None}
        else:
            raise ValueError("both accession and document required")
        publish_private_artifact(args.out, raw, limit=MAX_XML)
        print(canonical_json({**result, "source_sha256": hashlib.sha256(raw).hexdigest(),
                              "known_ns": known, "retrieved_at": datetime.now(UTC).isoformat(),
                              "authorizes_orders": False}))
        return 0
    except Exception:
        print('{"status":"SEC_ACQUISITION_REFUSED","authorizes_orders":false}')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
