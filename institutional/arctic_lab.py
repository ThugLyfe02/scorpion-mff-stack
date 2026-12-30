"""Disposable, local synthetic-only ArcticDB/MCP compatibility qualification."""
import os
import sys
import tempfile
from pathlib import Path
from .sources import ROOT, verify_sources

LIBRARY = "scorpion_synthetic"
SYMBOL = "sealed_prices"


def qualify(ledger, key, *, root=ROOT, allow_nonproduction=False):
    if allow_nonproduction is not True:
        raise PermissionError("explicit non-production evaluation authorization required")
    snapshot = ledger.load(key)
    pins = verify_sources(root)
    import pandas as pd
    from importlib.metadata import version
    vendor = Path(root) / "vendor/arcticdb_mcp"
    sys.path.insert(0, str(vendor))
    import arcticdb_mcp
    from arcticdb_mcp.tools.symbol_tools import read_symbol_page
    from arcticdb_mcp.connection import get_ac
    if not Path(arcticdb_mcp.__file__).resolve().is_relative_to(vendor.resolve()):
        raise RuntimeError("MCP import is not from verified source")
    # No operator-provided URI or credential may enter this qualification.
    previous = os.environ.get("ARCTICDB_URI")
    with tempfile.TemporaryDirectory(prefix="scorpion-arctic-synthetic-") as location:
        try:
            uri = "lmdb://" + location
            os.environ["ARCTICDB_URI"] = uri
            get_ac.cache_clear()
            ac = get_ac()
            lib = ac.create_library(LIBRARY)
            frame = pd.DataFrame(snapshot["rows"], columns=["event_us", "known_us", "price", "observation_digest"])
            frame.index = pd.to_datetime(frame.pop("event_us"), unit="us", utc=True)
            item = lib.write(SYMBOL, frame, metadata={"snapshot": key})
            version_id = item.version
            # Write a different latest version; pinned pages must still reproduce the first.
            revised = frame.copy()
            revised["price"] *= 2
            lib.write(SYMBOL, revised, prune_previous_versions=False)
            pd.testing.assert_frame_equal(lib.read(SYMBOL, as_of=version_id).data, frame, check_freq=False)
            offset, count = 0, 0
            while True:
                page = read_symbol_page(LIBRARY, SYMBOL, offset=offset, limit=2,
                                        columns=["price", "observation_digest"], as_of=version_id)
                if page["version"] != version_id or page["offset"] != offset or page["count"] != len(page["data"]):
                    raise RuntimeError("MCP pagination/version disagreement")
                for record in page["data"]:
                    expected = snapshot["rows"][count]
                    if record["price"] != expected[2] or record["observation_digest"] != expected[3]:
                        raise RuntimeError("MCP returned different evidence")
                    count += 1
                if not page["has_more"]:
                    break
                if page["next_offset"] != count or count <= offset or count >= len(frame):
                    raise RuntimeError("MCP pagination did not advance")
                offset = count
            if count != len(frame):
                raise RuntimeError("MCP row count mismatch")
            return {"scope": "synthetic-only", "snapshot": key, "rows_verified": count,
                    "arcticdb_runtime_version": version("arcticdb"), "arcticdb_source_commit": pins["ArcticDB"],
                    "source_build_verified": False, "mcp_commit": pins["arcticdb_mcp"],
                    "historical_version": version_id, "execution_authority": False}
        finally:
            get_ac.cache_clear()
            if previous is None:
                os.environ.pop("ARCTICDB_URI", None)
            else:
                os.environ["ARCTICDB_URI"] = previous
