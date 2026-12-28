import hashlib
from dataclasses import replace

import pytest

from scorpion.basilisk_compound import Artifact, Opportunity
from scorpion.citadel_receipt import ResearchInput, receipt, verify_receipt


def test_input_bound_receipt() -> None:
    inputs = ResearchInput(
        (Artifact("claim"),), frozenset(), (),
        (Opportunity("study", "key", 10, 2),), 2, ("claim",),
    )
    raw = receipt(inputs)
    digest = hashlib.sha256(raw).hexdigest()
    assert verify_receipt(raw, inputs, digest)
    assert not verify_receipt(raw + b" ", inputs, digest)
    assert not verify_receipt(raw, replace(inputs, budget=3), digest)
    assert not verify_receipt(raw, inputs, "0" * 64)


def test_invalid_claim() -> None:
    inputs = ResearchInput((), frozenset(), (), (), 0, ("missing",))
    with pytest.raises(ValueError, match="unregistered"):
        receipt(inputs)
