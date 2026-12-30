from gateway.limiter import RateLimiter


def test_bucket_drains_and_refills():
    now = [0.0]
    limiter = RateLimiter(per_minute=2, clock=lambda: now[0])
    assert [limiter.acquire("a") for _ in range(3)] == [0, 0, 30]
    now[0] = 30
    assert limiter.acquire("a") == 0
    assert limiter.acquire("a") == 30
