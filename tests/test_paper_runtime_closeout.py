from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from scorpion.paper_venue import PaperDeliveryError, VerifiedPrefixReader, _durable_prefix
from scorpion.paper_venue_hints import VenueHints, _message
from scorpion.session_service import journal_checkpoint_path, journal_identity_bytes


def _publish(path: Path, raw: bytes) -> None:
    path.write_bytes(raw)
    journal_checkpoint_path(path).write_text(json.dumps(journal_identity_bytes(raw)))


def test_incremental_prefix_cache_rehashes_old_bytes_and_decodes_only_tail(tmp_path):
    path = tmp_path / "capture"
    first = b'{"seq":1,"kind":"session_start"}\n'
    second = first+b'{"seq":2,"kind":"intent"}\n'
    _publish(path, first)
    cache = VerifiedPrefixReader(path)
    assert _durable_prefix(path, cache) == _durable_prefix(path)
    assert cache.decoded_records == 1
    _publish(path, second)
    assert _durable_prefix(path, cache) == _durable_prefix(path)
    assert cache.decoded_records == 2
    assert _durable_prefix(path, cache) == _durable_prefix(path)
    assert cache.decoded_records == 2
    # Even a recomputed checkpoint cannot legitimize a historical rewrite.
    _publish(path, second.replace(b"session_start", b"session_fault"))
    with pytest.raises(PaperDeliveryError, match="previous durable"):
        _durable_prefix(path, cache)
    _publish(path, first)
    with pytest.raises(PaperDeliveryError, match="regressed"):
        _durable_prefix(path, cache)


def test_prefix_cache_rejects_malformed_tail_even_with_matching_hash(tmp_path):
    path = tmp_path / "capture"
    first = b'{"seq":1}\n'
    _publish(path, first)
    cache = VerifiedPrefixReader(path)
    receipt, _ = _durable_prefix(path, cache)
    raw = first+b'{"seq":3}\n'
    path.write_bytes(raw)
    journal_checkpoint_path(path).write_text(json.dumps({
        **receipt, "records": 2, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
    }))
    with pytest.raises(PaperDeliveryError, match="sequence"):
        _durable_prefix(path, cache)


def test_stream_hint_coalescence_retains_racing_generation_and_no_payload():
    hints = VenueHints()
    hints.signal("connected")
    prior = hints.snapshot()
    for _ in range(1000):
        hints.signal("update")
    hints.signal("disconnected")
    later = hints.snapshot()
    assert later.generation == prior.generation+1001
    assert later.updates == 1000 and later.disconnects == 1 and not later.connected
    assert _message(b'{"stream":"trade_updates","data":{"event":"fill"}}')["stream"] == (
        "trade_updates"
    )
    with pytest.raises(ValueError, match="bound"):
        _message(b"x"*(256*1024+1))
