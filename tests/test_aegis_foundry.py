from scorpion.aegis_foundry import run_foundry


def test_foundry_combined_stream_faults():
    report = run_foundry()
    assert len(report.cases) == 32
    assert report.passed and not report.minimal_failures
    assert sum(c.actual_ready for c in report.cases) == 1
    assert not report.authorizes_orders
    assert report == run_foundry()
