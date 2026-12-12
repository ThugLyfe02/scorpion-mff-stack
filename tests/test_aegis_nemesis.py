from scorpion.aegis_nemesis import run_nemesis


def test_nemesis_detects_all_mutants_and_clean_control():
    report = run_nemesis()
    assert report.passed
    assert len(report.cases) == 10
    assert not report.authorizes_orders
    assert report == run_nemesis()


def test_nemesis_rejects_always_accept_and_always_alarm():
    assert not run_nemesis(lambda _: ()).passed
    assert not run_nemesis(lambda _: ("AUTHORITY_MISMATCH",)).passed
