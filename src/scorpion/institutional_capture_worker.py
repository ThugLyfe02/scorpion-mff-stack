"""One bounded offline drain with credentials provided by the operator's supervisor."""
from __future__ import annotations

import os
import time
from pathlib import Path

from .institutional_capture_spool import _object, drain
from .institutional_evidence_vault import _read
from .market_intelligence_assets import digest
from .paper_artifact_io import publish_private_artifact
from .provenance import canonical_json


def main() -> None:
    credentials = Path(os.environ["CREDENTIALS_DIRECTORY"])
    state = Path(os.environ["STATE_DIRECTORY"])
    policy = _object(_read(credentials / "policy", 32 << 10, private=True))
    pin = digest(_read(credentials / "policy-pin", 65, private=True).decode().strip())
    expected = digest(_read(credentials / "external-head", 65, private=True).decode().strip())
    as_of = time.time_ns()
    report = drain(state / "capture.db", state / "spool", policy, pin, expected, as_of)
    if report["head"] != expected:
        publish_private_artifact(state / "receipts" / f"{as_of}-{report['head']}.json",
                                 canonical_json(report).encode())
    # No market records, keys, identifiers, policy contents or paths in logs.
    print(canonical_json({"status": "DRAIN_COMPLETE", "records": report["records"],
                          "segments": report["segments"], "head": report["head"]}))


if __name__ == "__main__":
    main()
