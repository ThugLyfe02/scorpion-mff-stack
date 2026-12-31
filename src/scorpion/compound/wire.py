"""Small signed wire contract shared by two separate research repositories.

HMAC authenticates transport against parties without the operator's shared key.
It is not public-key attestation, trusted time, or a market-data license.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any, cast

MAX_WIRE = 32 * 1024 * 1024
SCHEMA = "scorpion.research.authenticated.v1"


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def key_from_env() -> bytes:
    try:
        value = bytes.fromhex(os.environ.get("SCORPION_EXCHANGE_KEY_HEX", ""))
    except ValueError as exc:
        raise ValueError("invalid exchange key") from exc
    if len(value) != 32:
        raise ValueError("inject a separate 32-byte exchange key via secret store")
    return value


def _validate(stream: str, role: str, key: bytes) -> None:
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", stream) or stream in {".", ".."}:
        raise ValueError("invalid stream identifier")
    if (
        role not in {"DELTA", "ACK", "CAPTURE_DELTA", "CAPTURE_ACK", "FORWARD_DELTA", "FORWARD_ACK"}
        or len(key) != 32
    ):
        raise ValueError("invalid role or key")


def signed(stream: str, role: str, payload: dict[str, Any], key: bytes) -> dict[str, Any]:
    _validate(stream, role, key)
    body = {"schema": SCHEMA, "role": role, "stream": stream, "payload": payload}
    return {**body, "mac": hmac.new(key, canonical(body), hashlib.sha256).hexdigest()}


def read_signed(path: Path, stream: str, role: str, key: bytes) -> dict[str, Any]:
    _validate(stream, role, key)
    if path.is_symlink():
        raise ValueError("signed transport file may not be symlink")
    with path.open("rb") as f:
        raw = f.read(MAX_WIRE + 1)
    if len(raw) > MAX_WIRE:
        raise ValueError("transport envelope exceeds byte budget")
    envelope = json.loads(raw)
    if not isinstance(envelope, dict) or set(envelope) != {
        "schema",
        "stream",
        "role",
        "payload",
        "mac",
    }:
        raise ValueError("invalid signed envelope")
    if (
        envelope["schema"] != SCHEMA
        or envelope["stream"] != stream
        or envelope["role"] != role
        or not isinstance(envelope["payload"], dict)
        or not isinstance(envelope["mac"], str)
    ):
        raise ValueError("transport identity or role mismatch")
    mac = envelope.pop("mac")
    expected = hmac.new(key, canonical(envelope), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(mac, expected):
        raise ValueError("transport authentication failed")
    return cast(dict[str, Any], envelope["payload"])


def position(payload: dict[str, Any]) -> tuple[int, str]:
    if set(payload) != {"sequence", "head"}:
        raise ValueError("invalid ACK fields")
    seq, head = payload["sequence"], payload["head"]
    if (
        type(seq) is not int
        or seq < 0
        or not isinstance(head, str)
        or not re.fullmatch(r"[0-9a-f]{64}", head)
    ):
        raise ValueError("invalid ACK cursor")
    return seq, head


def slot(root: Path, stream: str, role: str, sequence: int = 0) -> Path:
    _validate(stream, role, b"\x00" * 32)
    if type(sequence) is not int or sequence < 0:
        raise ValueError("invalid slot")
    names = {
        "DELTA": f"delta-{stream}-{sequence:020d}.json",
        "ACK": f"ack-{stream}.json",
        "CAPTURE_DELTA": f"capture-delta-{stream}-{sequence:020d}.json",
        "CAPTURE_ACK": f"capture-ack-{stream}.json",
        "FORWARD_DELTA": f"forward-delta-{stream}-{sequence:020d}.json",
        "FORWARD_ACK": f"forward-ack-{stream}.json",
    }
    name = names[role]
    return root / name


def publish(path: Path, envelope: dict[str, Any], *, replace: bool = False) -> None:
    content = canonical(envelope) + b"\n"
    if len(content) > MAX_WIRE:
        raise ValueError("transport envelope exceeds byte budget")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".wire-", dir=path.parent)
    try:
        # Permit the operator-configured shared exchange group to read the file.
        os.fchmod(fd, 0o640)
        with os.fdopen(fd, "wb") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        if replace:
            os.replace(temporary, path)
        else:
            try:
                os.link(temporary, path)
            except FileExistsError:
                if path.read_bytes() != content:
                    raise ValueError(
                        "different immutable transport envelope already published"
                    ) from None
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
