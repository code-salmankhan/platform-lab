from gate import breaches, percentile, summarize


def test_percentile_is_nearest_rank():
    values = [float(n) for n in range(1, 101)]
    assert (percentile(values, 50), percentile(values, 95), percentile([7.0], 99)) == (50, 95, 7)


def test_gate_passes_and_fails():
    good = summarize([(10, "200")] * 100)
    assert breaches(good, max_p95_ms=50, max_error_rate=0.01) == []
    bad = summarize([(10, "200")] * 90 + [(900, "502")] * 10)
    assert len(breaches(bad, max_p95_ms=50, max_error_rate=0.01)) == 2
