"""One supervisor-authorized capture transition; never auto-trust local state."""
from __future__ import annotations

import os
import time
from pathlib import Path

from .institutional_capture_checkpoint import apply, publish_receipt
from .institutional_capture_spool import _object
from .institutional_evidence_vault import _read
from .market_intelligence_assets import digest
from .provenance import canonical_json


def main() -> int:
    try:
        credentials = Path(os.environ["CREDENTIALS_DIRECTORY"])
        state = Path(os.environ["STATE_DIRECTORY"])
        policy = _object(_read(credentials/"policy", 32 << 10, private=True))
        pin = digest(_read(credentials/"policy-pin", 65, private=True).decode().strip())
        witness = digest(_read(credentials/"witness-key", 65, private=True).decode().strip())
        authorization = _object(_read(credentials/"authorization", 32 << 10, private=True))
        receipt = apply(state/"capture.db", state/"spool", policy, pin, authorization,
                        witness_key=witness, as_of_ns=time.time_ns())
        publish_receipt(state/"receipts", receipt)
        print(canonical_json({"status": "CHECKPOINT_RECEIPT_AVAILABLE",
                              "receipt_sha256": receipt["report_sha256"],
                              "authorizes_orders": False}))
        return 0
    except Exception:
        # Fail closed and remain free of raw market data, secrets, paths,
        # identities and exception payloads in the service logs.
        print('{"status":"CHECKPOINT_REFUSED_OR_PUBLICATION_PENDING","authorizes_orders":false}')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
