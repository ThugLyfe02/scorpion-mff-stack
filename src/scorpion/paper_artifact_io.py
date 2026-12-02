"""Bounded, private, atomic publication of new offline paper artifacts."""
from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path


def publish_private_artifact(path: Path, raw: bytes, *, limit: int = 32 << 20) -> str:
    """Publish complete bytes without replacing any existing file or symlink.

    A same-directory hard link makes the final name visible only after fsync.
    Unlike rename/replace, link fails if the destination already exists. A
    failed directory fsync is propagated even if the complete file is visible.
    """
    if not raw or len(raw) > limit:
        raise ValueError("paper artifact byte bound")
    fd, name = tempfile.mkstemp(prefix=".paper-publish-", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "wb") as handle:
            if handle.write(raw) != len(raw):
                raise OSError("paper artifact short write")
            handle.flush()
            os.fsync(handle.fileno())
        os.link(temporary, path, follow_symlinks=False)
        temporary.unlink()
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        temporary.unlink(missing_ok=True)
    return hashlib.sha256(raw).hexdigest()
