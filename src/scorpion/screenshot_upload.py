"""Private manual screenshot staging; an upload is not a trusted trade signal."""
from __future__ import annotations

import argparse
import hashlib
import os
import stat
import time
from pathlib import Path
from typing import Any

from .institutional_filings import MAX_NS
from .market_intelligence_assets import integer
from .paper_artifact_io import publish_private_artifact
from .provenance import canonical_json, stable_hash
from .screenshot_trade_intelligence import MAX_IMAGE, png_dimensions


def stage(source: Path, directory: Path, *, received_ns: int | None = None) -> dict[str, Any]:
    """Store immutable private PNG and provenance receipt, without authenticating its claims.

    A source signer must separately obtain original authorized message metadata.
    Deduplication uses the exact image bytes, not a client-supplied filename.
    """
    fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise ValueError("regular upload required")
        raw = handle.read(MAX_IMAGE+1)
    return stage_bytes(raw, directory, received_ns=received_ns)


def stage_bytes(raw: bytes, directory: Path, *, received_ns: int | None = None) -> dict[str, Any]:
    """Content-addressed staging for trusted local interfaces, never order admission."""
    stamp = integer(time.time_ns() if received_ns is None else received_ns, 1, MAX_NS)
    info = directory.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077
            or info.st_uid != os.geteuid()):
        raise ValueError("private owned upload directory required")
    width, height = png_dimensions(raw)
    pin = hashlib.sha256(raw).hexdigest()
    image_path = directory/(pin+".png")
    receipt_path = directory/(pin+".json")
    # An incomplete previous upload is deliberately not overwritten. Operator
    # reconciliation is required, rather than issuing another receipt or signal.
    if image_path.exists() or receipt_path.exists():
        raise ValueError("duplicate or incomplete upload; reconcile staged entry")
    receipt = {"schema": "scorpion.screenshot-manual-upload.v1", "authority": "RESEARCH_ONLY",
               "image_sha256": pin, "received_ns": stamp, "width": width, "height": height,
               "source_authenticity_verified": False, "requires_independent_provenance": True,
               "authorizes_orders": False, "authorizes_live_trading": False}
    result = {**receipt, "report_sha256": stable_hash(receipt)}
    publish_private_artifact(image_path, raw, limit=MAX_IMAGE)
    publish_private_artifact(receipt_path, canonical_json(result).encode())
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", type=Path, required=True)
    parser.add_argument("--private-inbox", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = stage(args.image, args.private_inbox)
        print(canonical_json(result))
    except (ValueError, OSError):
        parser.exit(1, "manual upload refused; no trade authorized\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

