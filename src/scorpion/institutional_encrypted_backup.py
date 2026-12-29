"""Authenticated, bounded offline backup of independently sealed capture archives.

No network, key generation/persistence, order authority, or automatic pruning.
Each backup derives a unique AES-256-GCM key from an operator-provisioned
32-byte master key and fresh 256-bit random salt; frame ordinals are nonces.
"""
from __future__ import annotations

import hashlib
import io
import os
import tempfile
from collections.abc import Buffer
from pathlib import Path
from typing import Any, BinaryIO

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from . import institutional_capture_epoch as epoch
from .institutional_capture_checkpoint import _private_directory
from .institutional_capture_spool import MAX_SEGMENTS, MAX_TOTAL_BYTES
from .market_intelligence_assets import digest
from .provenance import stable_hash

MAGIC = b"SCORPION-EPOCH-AEAD-V1\0"
CHUNK = 1 << 20
MAX_PLAINTEXT = MAX_TOTAL_BYTES + MAX_SEGMENTS + epoch.MAX_HEADER + 1
HEADER_BYTES = len(MAGIC) + 64
TAG_BYTES = 16
INFO = b"scorpion.capture-epoch.backup.aes256gcm.v1"


def _key(path: Path) -> bytes:
    with epoch._open_archive(path) as handle:
        key = handle.read(33)
    if len(key) != 32:
        raise ValueError("backup key must contain exactly 32 random bytes")
    return key


def _cipher(key: bytes, header: bytes) -> AESGCM:
    return AESGCM(HKDF(algorithm=hashes.SHA256(), length=32,
                       salt=header[len(MAGIC):len(MAGIC)+32], info=INFO).derive(key))


def _nonce(index: int) -> bytes:
    return index.to_bytes(12, "big")


def _aad(header: bytes, index: int, size: bytes) -> bytes:
    return header + _nonce(index) + size


def _exact(handle: BinaryIO, length: int) -> bytes:
    result = handle.read(length)
    if len(result) != length:
        raise ValueError("truncated encrypted backup")
    return result


class _DecryptedStream(io.RawIOBase):
    """Expose only authenticated plaintext; terminal frame verifies exact EOF and pin."""

    def __init__(self, handle: BinaryIO, key: bytes, seal: str, expected_backup: str) -> None:
        super().__init__()
        self.handle = handle
        self.expected_backup = digest(expected_backup)
        self.header = _exact(handle, HEADER_BYTES)
        if (not self.header.startswith(MAGIC)
                or self.header[-32:] != bytes.fromhex(digest(seal))):
            raise ValueError("encrypted backup format or seal mismatch")
        self.cipher = _cipher(key, self.header)
        self.hasher = hashlib.sha256(self.header)
        self.index = 0
        self.total = 0
        self.pending = b""
        self.offset = 0
        self.terminal = False
        self.short_frame = False

    def readable(self) -> bool:
        return True

    def _next(self) -> None:
        length = _exact(self.handle, 4)
        size = int.from_bytes(length, "big")
        if (size > CHUNK or self.total + size > MAX_PLAINTEXT
                or (self.short_frame and size != 0)):
            raise ValueError("encrypted backup frame bound")
        ciphertext = _exact(self.handle, size + TAG_BYTES)
        try:
            plaintext = self.cipher.decrypt(
                _nonce(self.index), ciphertext, _aad(self.header, self.index, length))
        except InvalidTag as exc:
            raise ValueError("encrypted backup authentication failed") from exc
        self.hasher.update(length)
        self.hasher.update(ciphertext)
        self.index += 1
        self.total += size
        if size == 0:
            if self.handle.read(1):
                raise ValueError("encrypted backup trailing bytes")
            if self.hasher.hexdigest() != self.expected_backup:
                raise ValueError("external encrypted backup digest mismatch")
            self.terminal = True
        else:
            self.short_frame = size < CHUNK
            self.pending = plaintext
            self.offset = 0

    def readinto(self, b: Buffer) -> int:
        view = memoryview(b).cast("B")
        if not view:
            return 0
        if self.offset == len(self.pending) and not self.terminal:
            self.pending = b""
            self.offset = 0
            self._next()
        quantum = min(len(view), len(self.pending) - self.offset)
        view[:quantum] = memoryview(self.pending)[self.offset:self.offset+quantum]
        self.offset += quantum
        return quantum


def _report(receipt: dict[str, Any], backup_sha256: str) -> dict[str, Any]:
    result = {"schema": "scorpion.capture-encrypted-backup.v1", "authority": "RESEARCH_ONLY",
              "cipher": "AES-256-GCM/HKDF-SHA256", "backup_sha256": backup_sha256,
              "epoch_verification": receipt, "encrypted_bytes_verified": True,
              "authorizes_orders": False, "authorizes_redistribution": False,
              "authorizes_deletion": False, "authorizes_model_promotion": False}
    return {**result, "report_sha256": stable_hash(result)}


def verify(path: Path, key_file: Path, *, expected_backup: str, expected_seal: str,
           witness_key: str, as_of_ns: int) -> dict[str, Any]:
    """No plaintext file is created. Both independent external pins are mandatory."""
    with epoch._open_archive(path) as handle, io.BufferedReader(
            _DecryptedStream(handle, _key(key_file), expected_seal, expected_backup)) as decoded:
        receipt = epoch._consume_handle(decoded, expected_seal=expected_seal,
                                        witness_key=witness_key, as_of_ns=as_of_ns)
    return _report(receipt, expected_backup)


def restore(path: Path, destination: Path, key_file: Path, *, expected_backup: str,
            expected_seal: str, witness_key: str, as_of_ns: int) -> dict[str, Any]:
    """Publish a new journal only after authenticated EOF, pin, and signature replay."""
    with epoch._open_archive(path) as handle, io.BufferedReader(
            _DecryptedStream(handle, _key(key_file), expected_seal, expected_backup)) as decoded:
        receipt = epoch._restore_handle(decoded, destination, expected_seal=expected_seal,
                                        witness_key=witness_key, as_of_ns=as_of_ns)
    return _report(receipt, expected_backup)


def encrypt(path: Path, destination: Path, key_file: Path, *, expected_seal: str,
            witness_key: str, as_of_ns: int) -> dict[str, Any]:
    """Encrypt the archived bytes; reverify the actual candidate before publication."""
    _private_directory(destination.parent)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError("encrypted backup destination exists")
    key = _key(key_file)
    header = MAGIC + os.urandom(32) + bytes.fromhex(digest(expected_seal))
    cipher = _cipher(key, header)
    hasher = hashlib.sha256(header)
    fd, name = tempfile.mkstemp(prefix=".epoch-encrypted-", dir=destination.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "wb") as out, epoch._open_archive(path) as source:
            out.write(header)
            index = total = 0
            while True:
                raw = source.read(CHUNK)
                total += len(raw)
                if total > MAX_PLAINTEXT:
                    raise ValueError("encrypted backup plaintext bound")
                length = len(raw).to_bytes(4, "big")
                ciphertext = cipher.encrypt(_nonce(index), raw, _aad(header, index, length))
                out.write(length)
                out.write(ciphertext)
                hasher.update(length)
                hasher.update(ciphertext)
                index += 1
                if not raw:
                    break
            out.flush()
            os.fsync(out.fileno())
        pin = hasher.hexdigest()
        report = verify(temporary, key_file, expected_backup=pin,
                        expected_seal=expected_seal, witness_key=witness_key, as_of_ns=as_of_ns)
        epoch._publish(temporary, destination)
        return report
    finally:
        temporary.unlink(missing_ok=True)
