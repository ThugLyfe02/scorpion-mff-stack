import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scorpion.options_paper_execution import DispatchPermit
from scorpion.options_paper_operator import load_permit
from scorpion.provenance import canonical_json


class TestOptionsOperator(TestCase):
    def test_parse_exact_private_signed_permit(self) -> None:
        now = datetime.now(UTC)
        key = Ed25519PrivateKey.generate()
        permit = DispatchPermit(
            "test-account", "ok-" + "a" * 40, "SUBMIT", "a" * 64, "b" * 64,
            now, now + timedelta(seconds=20), b"",
        )
        payload = json.loads(canonical_json(permit.payload()))
        payload["signature"] = key.sign(canonical_json(permit.payload()).encode()).hex()
        with TemporaryDirectory() as directory:
            path = Path(directory) / "permit.json"
            path.write_text(json.dumps(payload))
            path.chmod(0o600)
            loaded = load_permit(path)
            self.assertEqual(loaded.payload(), permit.payload())
            self.assertTrue(loaded.verify(key.public_key().public_bytes_raw(), now))
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                load_permit(path)
            path.chmod(0o600)
            path.write_text(json.dumps(dict(payload, extra="refuse")))
            with self.assertRaises(ValueError):
                load_permit(path)
            path.write_text('{"account":"first","account":"second"}')
            with self.assertRaises(ValueError):
                load_permit(path)
