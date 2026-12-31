import hashlib
import json
from copy import deepcopy
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scorpion.hive_qualification import run_qualification
from scorpion.institutional_evidence_vault import (
    _HOST_CHECKS,
    audit_sources,
    disclose,
    prepare,
    project,
    signing_bytes,
    verify,
)
from scorpion.paper_runtime_lab import run_paper_runtime_lab
from scorpion.provenance import canonical_json, stable_hash

NOW = datetime(2026, 12, 28, 18, tzinfo=UTC)
AUDIENCE = "ab" * 16
ISSUE = "2026-12-28T17:00:00Z"
EXPIRY = "2026-12-30T17:00:00Z"


def host_fixture() -> dict[str, object]:
    checks = dict.fromkeys(_HOST_CHECKS, True)
    checks["broker_stream"] = False
    return {
        "schema": "scorpion.private-paper-host-readiness.v1",
        "authority": "READ_ONLY", "checks": checks,
        "blockers": ["broker_stream"], "opening_readiness_checks_passed": False,
        "authorizes_orders": False, "authorizes_download": False,
        "certifies_live_entitlement": False, "certifies_independent_identity": False,
        "certifies_execution": False, "private_fixture": "DO-NOT-DISCLOSE-ACCOUNT-ID",
    }


class TestInstitutionalVault(TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.hive = run_qualification()
        cls.runtime = json.loads(canonical_json(asdict(run_paper_runtime_lab())))

    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.key = Ed25519PrivateKey.generate()
        self.pub = self.key.public_key().public_bytes_raw()
        self.sources = [
            self.source("HIVE_SYNTHETIC", self.hive, "hive"),
            self.source("HOST_READINESS", host_fixture(), "host"),
            self.source("PAPER_RUNTIME_SYNTHETIC", self.runtime, "runtime"),
        ]

    def source(self, kind, report, name):  # type: ignore[no-untyped-def]
        path = self.root / (name + ".json")
        raw = canonical_json(report).encode()
        path.write_bytes(raw)
        path.chmod(0o600)
        return kind, path, hashlib.sha256(raw).hexdigest()

    def vault(self, approved=None, **kwargs):  # type: ignore[no-untyped-def]
        params = {"audience": AUDIENCE, "sequence": 1, "predecessor": None, "issued_at": ISSUE,
                  "expires_at": EXPIRY, "approved": [0, 2] if approved is None else approved}
        return prepare(self.sources, **(params | kwargs))

    def package(self, vault=None):  # type: ignore[no-untyped-def]
        vault = self.vault() if vault is None else vault
        release = vault["release"]
        pin = stable_hash(release)
        sig = self.key.sign(signing_bytes(release)).hex()
        return disclose(vault, sig, self.pub, audience=AUDIENCE, as_of=NOW, release_pin=pin), pin

    def assert_verified(self, package, pin, **kwargs):  # type: ignore[no-untyped-def]
        values = {"audience": AUDIENCE, "as_of": NOW, "release_pin": pin,
                  "prior_pin": None, "prior_sequence": 0}
        return verify(package, self.pub, **(values | kwargs))

    def test_actual_hive_and_paper_replay_projection(self) -> None:
        h = project("HIVE_SYNTHETIC", self.hive)
        r = project("PAPER_RUNTIME_SYNTHETIC", self.runtime)
        self.assertEqual(h["passed"], self.hive["passed"])
        self.assertEqual(r["total"], len(self.runtime["cases"])+len(self.runtime["stream_schedules"]))
        self.assertEqual(r["stage"], "SYNTHETIC_ONLY")
        p = project("HOST_READINESS", host_fixture())
        self.assertEqual(p["status"], "INCOMPLETE_OR_FAILED")
        self.assertEqual(p["passed"], len(_HOST_CHECKS)-1)

    def test_selective_disclosure_no_hidden_claim_or_source_fingerprints(self) -> None:
        vault = self.vault()
        pkg, pin = self.package(vault)
        result = self.assert_verified(pkg, pin)
        self.assertEqual(result["undisclosed_count"], 1)
        self.assertTrue(result["signature_and_inclusion_verified"])
        for field in ("source_authenticity_verified", "reviewer_independence_verified",
                      "certifies_performance", "authorizes_orders", "authorizes_promotion",
                      "authorizes_data_redistribution"):
            self.assertIs(result[field], False)
        serialized = canonical_json(pkg)
        for row in vault["entries"]:
            self.assertNotIn(row["source_sha256"], serialized)
            self.assertNotIn(row["source_salt"], serialized)
        self.assertNotIn(vault["entries"][1]["salt"], serialized)
        self.assertNotIn("HOST_READINESS", serialized)
        self.assertNotIn("DO-NOT-DISCLOSE", serialized)
        self.assertNotIn(str(self.root), serialized)

    def test_disclosed_failed_claim_stays_failed(self) -> None:
        pkg, pin = self.package(self.vault([1]))
        result = self.assert_verified(pkg, pin)
        self.assertEqual(result["claims"][0]["status"], "INCOMPLETE_OR_FAILED")  # type: ignore[index]

    def test_fresh_random_commitments_for_same_source(self) -> None:
        a, b = self.vault(), self.vault()
        self.assertNotEqual(a["release"]["root"], b["release"]["root"])
        for x, y in zip(a["entries"], b["entries"], strict=True):
            self.assertNotEqual(x["claim"]["source_commitment"], y["claim"]["source_commitment"])

    def test_wrong_key_audience_pin_future_and_expiry(self) -> None:
        pkg, pin = self.package()
        with self.assertRaises(ValueError):
            verify(pkg, Ed25519PrivateKey.generate().public_key().public_bytes_raw(),
                   audience=AUDIENCE, as_of=NOW, release_pin=pin, prior_pin=None, prior_sequence=0)
        for kwargs in (
            {"audience": "cd"*16}, {"release_pin": "f"*64},
            {"as_of": NOW-timedelta(days=1)}, {"as_of": NOW+timedelta(days=3)},
            {"as_of": NOW.replace(tzinfo=None)},
        ):
            with self.assertRaises(ValueError):
                self.assert_verified(pkg, pin, **kwargs)

    def test_reject_missing_added_reordered_or_modified_proofs(self) -> None:
        package, pin = self.package()
        mutations = (
            lambda x: x["proofs"].pop(),
            lambda x: x["proofs"].append(x["proofs"][0]),
            lambda x: x["proofs"].reverse(),
            lambda x: x["proofs"][0].update(index=1),
            lambda x: x["proofs"][0].update(index=False),
            lambda x: x["proofs"][0].update(salt="00"*32),
            lambda x: x["proofs"][0]["siblings"].append("aa"*32),
            lambda x: x["proofs"][0]["siblings"].__setitem__(0, "ab"*32),
            lambda x: x["proofs"][0]["claim"].update(total=99999),
            lambda x: x["proofs"][0]["claim"].update(secret="bad"),
        )
        for mutation in mutations:
            copy = deepcopy(package)
            mutation(copy)
            with self.assertRaises(ValueError):
                self.assert_verified(copy, pin)

    def test_signature_covers_approved_roster_and_hidden_vault(self) -> None:
        vault = self.vault()
        release = vault["release"]
        pin, sig = stable_hash(release), self.key.sign(signing_bytes(release)).hex()
        modified = deepcopy(vault)
        modified["release"]["approved_indices"] = [0, 1, 2]
        with self.assertRaises(ValueError):
            disclose(modified, sig, self.pub, audience=AUDIENCE, as_of=NOW,
                     release_pin=stable_hash(modified["release"]))
        modified = deepcopy(vault)
        modified["entries"][1]["claim"]["passed"] = 0
        with self.assertRaises(ValueError):
            disclose(modified, sig, self.pub, audience=AUDIENCE, as_of=NOW, release_pin=pin)
        modified = deepcopy(vault)
        modified["entries"][1]["source_sha256"] = "ab"*32
        with self.assertRaises(ValueError):
            disclose(modified, sig, self.pub, audience=AUDIENCE, as_of=NOW, release_pin=pin)

    def test_successor_requires_external_pin_and_exact_sequence(self) -> None:
        _, first = self.package()
        pkg, second = self.package(self.vault(sequence=2, predecessor=first))
        self.assert_verified(pkg, second, prior_pin=first, prior_sequence=1)
        for kwargs in ({"prior_pin": first, "prior_sequence": 0},
                       {"prior_pin": "ab"*32, "prior_sequence": 1}, {}):
            with self.assertRaises(ValueError):
                self.assert_verified(pkg, second, **kwargs)

    def test_reject_duplicate_sources_and_byte_pins(self) -> None:
        self.sources.append(self.sources[0])
        with self.assertRaises(ValueError):
            self.vault()
        self.sources.pop()
        kind, path, _ = self.sources[0]
        self.sources[0] = (kind, path, "a"*64)
        with self.assertRaises(ValueError):
            self.vault()

    def test_semantic_duplicates_cannot_inflate_roster(self) -> None:
        raw = json.dumps(self.hive, indent=2).encode()
        target = self.root / "duplicate.json"
        target.write_bytes(raw)
        target.chmod(0o600)
        self.sources.append(("HIVE_SYNTHETIC", target, hashlib.sha256(raw).hexdigest()))
        with self.assertRaises(ValueError):
            self.vault()

    def test_private_source_and_symlink_required(self) -> None:
        kind, path, digest = self.sources[0]
        path.chmod(0o644)
        with self.assertRaises(ValueError):
            self.vault()
        path.chmod(0o600)
        link = self.root / "link.json"
        link.symlink_to(path)
        self.sources[0] = kind, link, digest
        with self.assertRaises(OSError):
            self.vault()

    def test_reject_mismatched_report_fields_and_aggregate_claims(self) -> None:
        bad = deepcopy(self.hive)
        bad["passed"] = 0
        with self.assertRaises(ValueError):
            project("HIVE_SYNTHETIC", bad)
        bad = deepcopy(self.hive)
        bad["checks"][0]["observed"] = "contradiction"  # type: ignore[index]
        with self.assertRaises(ValueError):
            project("HIVE_SYNTHETIC", bad)
        bad = deepcopy(self.runtime)
        bad["authorizes_orders"] = True
        with self.assertRaises(ValueError):
            project("PAPER_RUNTIME_SYNTHETIC", bad)
        bad = host_fixture()
        bad["opening_readiness_checks_passed"] = True
        with self.assertRaises(ValueError):
            project("HOST_READINESS", bad)

    def test_invalid_approved_roster_and_release_lifetime(self) -> None:
        for i in ([], [0, 0], [2, 0], [3], [False]):
            with self.assertRaises(ValueError):
                self.vault(i)
        for kwargs in ({"sequence": 2}, {"expires_at": ISSUE},
                       {"expires_at": "2027-12-30T17:00:00Z"}, {"audience": "Ryan"}):
            with self.assertRaises(ValueError):
                self.vault(**kwargs)

    def test_single_leaf_and_all_three_non_power_of_two(self) -> None:
        pkg, pin = self.package(self.vault([0, 1, 2]))
        self.assertEqual(self.assert_verified(pkg, pin)["undisclosed_count"], 0)
        self.sources = self.sources[:1]
        pkg, pin = self.package(self.vault([0]))
        self.assertEqual(pkg["proofs"][0]["siblings"], [])
        self.assertEqual(self.assert_verified(pkg, pin)["undisclosed_count"], 0)

    def test_independent_source_audit_includes_undisclosed_sources(self) -> None:
        vault = self.vault()
        paths = [source[1] for source in self.sources]
        audited = audit_sources(vault, paths)
        self.assertEqual(audited["sources_recomputed"], 3)
        self.assertTrue(audited["all_source_projections_match"])
        self.assertFalse(audited["source_authenticity_verified"])
        with self.assertRaises(ValueError):
            audit_sources(vault, paths[:2])
        with self.assertRaises(ValueError):
            audit_sources(vault, list(reversed(paths)))
        paths[1].write_text("{}")
        with self.assertRaises(ValueError):
            audit_sources(vault, paths)

    def test_source_audit_detects_forged_projection_before_signing(self) -> None:
        vault = self.vault()
        vault["entries"][1]["claim"]["passed"] = 0
        with self.assertRaises(ValueError):
            audit_sources(vault, [source[1] for source in self.sources])
