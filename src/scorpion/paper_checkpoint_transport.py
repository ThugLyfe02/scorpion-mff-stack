"""Bounded mutually authenticated HTTPS transport for an independent witness.

The worker does not import this module. No endpoint is contacted without an
explicit operator command; the signing key is required only on the witness.
"""
from __future__ import annotations

import asyncio
import hashlib
import sqlite3
import ssl
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import ClientError, ClientSession, ClientTimeout, TCPConnector, web

from .execution_meta_labels import _unique_json
from .paper_checkpoint import (
    MAX_CHECKPOINT_BYTES,
    MAX_RECEIPT_BYTES,
    CheckpointTrust,
    PaperCheckpointWitness,
    require_private_regular_file,
    verify_witness_receipt,
)

_UPLOAD_TOTAL_SECONDS = 5.0


def upload_checkpoint(
    raw: bytes, *, trust: CheckpointTrust, ca: Path, client_certificate: Path,
    client_key: Path, clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> bytes:
    """One POST, no redirects or ambient proxies; uncertain replies are not success.

    Retry only the exact retained request bytes. The witness returns the same
    signed receipt for an exact retry of its latest accepted request.
    """
    if not 0 < len(raw) <= MAX_CHECKPOINT_BYTES:
        raise ValueError("checkpoint upload byte bound")
    request = _unique_json(raw)
    url = urlsplit(trust.endpoint)
    require_private_regular_file(client_key)
    context = ssl.create_default_context(cafile=str(ca))
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(str(client_certificate), str(client_key))
    if url.scheme != "https" or not url.hostname or url.path != "/v2/paper-checkpoints":
        raise ValueError("checkpoint endpoint must be pinned HTTPS")
    async def send() -> bytes:
        timeout = ClientTimeout(total=_UPLOAD_TOTAL_SECONDS, connect=2, sock_read=2,
                                ceil_threshold=10)
        try:
            async with ClientSession(
                connector=TCPConnector(ssl=context, limit=1, force_close=True),
                timeout=timeout, trust_env=False, auto_decompress=False,
            ) as client, client.post(
                trust.endpoint, data=raw, allow_redirects=False,
                headers={"Content-Type": "application/json", "Accept": "application/json",
                         "Accept-Encoding": "identity"},
            ) as response:
                if response.status != 200 or response.headers.get(
                    "Content-Encoding", "identity",
                ) != "identity":
                    raise ValueError("checkpoint upload not acknowledged")
                chunks = bytearray()
                async for chunk in response.content.iter_chunked(MAX_RECEIPT_BYTES + 1):
                    chunks.extend(chunk)
                    if len(chunks) > MAX_RECEIPT_BYTES:
                        raise ValueError("checkpoint upload receipt bound")
                return bytes(chunks)
        except (OSError, ClientError, TimeoutError):
            raise ValueError("checkpoint upload outcome uncertain; retain exact request") from None

    receipt_raw = asyncio.run(send())
    receipt = verify_witness_receipt(receipt_raw, trust, as_of=clock())
    if (
        receipt.request_sha256 != hashlib.sha256(raw).hexdigest()
        or receipt.previous_receipt_sha256 != request.get("previous_receipt_sha256")
        or (receipt.sequence, receipt.ledger_head) != (
            request.get("sequence"), request.get("ledger_head"),
        )
    ):
        raise ValueError("checkpoint upload receipt does not bind request")
    return receipt_raw


def witness_ssl_context(*, certificate: Path, private_key: Path, client_ca: Path) -> ssl.SSLContext:
    require_private_regular_file(private_key)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.verify_mode = ssl.CERT_REQUIRED
    context.load_verify_locations(cafile=str(client_ca))
    context.load_cert_chain(str(certificate), str(private_key))
    return context


def witness_application(witness: PaperCheckpointWitness) -> web.Application:
    capacity = asyncio.Semaphore(4)

    async def accept(request: web.Request) -> web.Response:
        transport = request.transport
        ssl_object = transport.get_extra_info("ssl_object") if transport is not None else None
        peer = ssl_object.getpeercert(binary_form=True) if ssl_object is not None else None
        if not isinstance(peer, bytes) or hashlib.sha256(peer).hexdigest() != (
            witness.trust.client_certificate_sha256
        ):
            return web.json_response({"ok": False, "reason": "client_not_authorized"}, status=403)
        if request.headers.get("Content-Encoding", "identity") != "identity":
            return web.json_response({"ok": False, "reason": "encoding_refused"}, status=415)
        if request.content_type != "application/json" or (
            request.content_length is None or not 0 < request.content_length <= MAX_CHECKPOINT_BYTES
        ):
            return web.json_response({"ok": False, "reason": "request_bound"}, status=413)
        if capacity.locked():
            return web.json_response({"ok": False, "reason": "witness_busy"}, status=503)
        async with capacity:
            try:
                async with asyncio.timeout(5):
                    raw = await request.read()
                receipt = await asyncio.to_thread(witness.accept, raw, now=datetime.now(UTC))
            except (ValueError, TimeoutError):
                return web.json_response({"ok": False, "reason": "checkpoint_refused"}, status=409)
            except (OSError, sqlite3.Error):
                return web.json_response({"ok": False, "reason": "custody_unavailable"}, status=503)
        return web.Response(body=receipt, content_type="application/json")

    app = web.Application(
        client_max_size=MAX_CHECKPOINT_BYTES,
        handler_args={"auto_decompress": False, "keepalive_timeout": 5,
                      "max_headers": 32, "max_field_size": 8192},
    )
    app.router.add_post("/v2/paper-checkpoints", accept)
    return app


def serve_witness(
    witness: PaperCheckpointWitness, *, host: str, port: int,
    certificate: Path, private_key: Path, client_ca: Path,
) -> None:
    if not 1 <= port <= 65535:
        raise ValueError("invalid witness port")
    web.run_app(
        witness_application(witness), host=host, port=port, backlog=16,
        ssl_context=witness_ssl_context(
            certificate=certificate, private_key=private_key, client_ca=client_ca,
        ), access_log=None, print=None, shutdown_timeout=10, keepalive_timeout=5,
    )
