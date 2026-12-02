"""Actual loopback TLS handshake and signed witness receipt; no external network."""
from __future__ import annotations

import asyncio
import gzip
import hashlib
import http.client
import socket
import ssl
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from aiohttp import ClientSession, TCPConnector, web
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from scorpion.paper_artifact_io import publish_private_artifact
from scorpion.paper_checkpoint import (
    PaperCheckpointWitness,
    prepare_checkpoint,
    verify_witness_receipt,
)
from scorpion.paper_checkpoint_transport import (
    upload_checkpoint,
    witness_application,
    witness_ssl_context,
)
from scorpion.provenance import stable_hash
from tests.test_paper_checkpoint_custody import NOW
from tests.test_paper_checkpoint_custody import custody as custody_fixture


@pytest.fixture
def custody(tmp_path):
    return custody_fixture.__wrapped__(tmp_path)


def tls_material(tmp_path):
    actual = datetime.now(UTC)
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "fixture CA")])
    ca = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name)
          .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
          .not_valid_before(actual - timedelta(days=1))
          .not_valid_after(actual + timedelta(days=1))
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), False)
          .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
                         False)
          .add_extension(x509.KeyUsage(True, False, False, False, False, True, True, None, None),
                         critical=True).sign(ca_key, hashes.SHA256()))
    ca_path = tmp_path / "ca.pem"
    publish_private_artifact(ca_path, ca.public_bytes(serialization.Encoding.PEM))
    result = {"ca": ca_path}
    for label, usage in (("server", ExtendedKeyUsageOID.SERVER_AUTH),
                         ("client", ExtendedKeyUsageOID.CLIENT_AUTH),
                         ("unapproved", ExtendedKeyUsageOID.CLIENT_AUTH)):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, label)])
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(ca_name)
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(actual - timedelta(hours=1))
                .not_valid_after(actual + timedelta(hours=1))
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(
                    ca_key.public_key()), False)
                .add_extension(x509.ExtendedKeyUsage([usage]), critical=True)
                .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), False)
                .sign(ca_key, hashes.SHA256()))
        cert_path, key_path = tmp_path / (label + ".pem"), tmp_path / (label + ".key")
        publish_private_artifact(cert_path, cert.public_bytes(serialization.Encoding.PEM))
        publish_private_artifact(key_path, key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ))
        result[label] = (cert_path, key_path, hashlib.sha256(
            cert.public_bytes(serialization.Encoding.DER),
        ).hexdigest())
    return result


@pytest.mark.asyncio
async def test_mtls_witness_roundtrip_and_client_certificate_pin(custody, tmp_path, monkeypatch):
    import scorpion.paper_checkpoint_transport as transport

    class FixtureClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW + timedelta(seconds=1)

    monkeypatch.setattr(transport, "datetime", FixtureClock)
    ledger, _, _, trust, original = custody
    tls = tls_material(tmp_path)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    endpoint = f"https://localhost:{port}/v2/paper-checkpoints"
    trust = replace(
        trust, endpoint=endpoint, client_certificate_sha256=tls["client"][2],
        digest=stable_hash((trust.digest, endpoint, tls["client"][2])),
    )
    witness_path = tmp_path / "tls-witness.db"
    PaperCheckpointWitness.initialize(witness_path, trust)
    witness = PaperCheckpointWitness(witness_path, trust, original.key)
    runner = web.AppRunner(witness_application(witness), access_log=None)
    await runner.setup()
    site = web.SockSite(runner, sock, ssl_context=witness_ssl_context(
        certificate=tls["server"][0], private_key=tls["server"][1], client_ca=tls["ca"],
    ))
    await site.start()
    try:
        raw = prepare_checkpoint(
            ledger_path=ledger.path, policy=ledger.policy, trust=trust, captured_at=NOW,
        )
        kwargs = {
            "trust": trust, "ca": tls["ca"], "client_certificate": tls["client"][0],
            "client_key": tls["client"][1], "clock": lambda: NOW + timedelta(seconds=2),
        }
        accepted = await asyncio.to_thread(upload_checkpoint, raw, **kwargs)
        assert verify_witness_receipt(accepted, trust).sequence == 1
        assert await asyncio.to_thread(upload_checkpoint, raw, **kwargs) == accepted
        with pytest.raises(ValueError, match="not acknowledged"):
            await asyncio.to_thread(upload_checkpoint, raw, **{
                **kwargs, "client_certificate": tls["unapproved"][0],
                "client_key": tls["unapproved"][1],
            })

        def missing_certificate():
            context = ssl.create_default_context(cafile=str(tls["ca"]))
            client = http.client.HTTPSConnection("localhost", port, timeout=2, context=context)
            try:
                client.request("POST", "/v2/paper-checkpoints", raw)
                client.getresponse()
            finally:
                client.close()

        with pytest.raises((OSError, http.client.HTTPException)):
            await asyncio.to_thread(missing_certificate)

        client_context = ssl.create_default_context(cafile=str(tls["ca"]))
        client_context.load_cert_chain(str(tls["client"][0]), str(tls["client"][1]))
        async with (
            ClientSession(connector=TCPConnector(ssl=client_context)) as client,
            client.post(endpoint, data=gzip.compress(raw), headers={
                "Content-Type": "application/json", "Content-Encoding": "gzip",
            }) as response,
        ):
            assert response.status == 415

        original_accept = witness.accept

        def delayed_accept(raw, *, now):
            time.sleep(0.2)
            return original_accept(raw, now=now)

        monkeypatch.setattr(witness, "accept", delayed_accept)
        monkeypatch.setattr(transport, "_UPLOAD_TOTAL_SECONDS", 0.05)
        started = time.monotonic()
        with pytest.raises(ValueError, match="outcome uncertain"):
            await asyncio.to_thread(upload_checkpoint, raw, **kwargs)
        assert time.monotonic() - started < 1
        await asyncio.sleep(0.25)
        monkeypatch.setattr(transport, "_UPLOAD_TOTAL_SECONDS", 5.0)
        monkeypatch.setattr(witness, "accept", original_accept)
        assert await asyncio.to_thread(upload_checkpoint, raw, **kwargs) == accepted
    finally:
        await runner.cleanup()
