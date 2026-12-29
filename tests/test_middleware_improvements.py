"""The rate limiter keeps its memory bounded."""

from src.middleware import RateLimiter


class TestRateLimiterMemoryBounds:
    """Test that RateLimiter properly bounds memory usage."""

    def test_evicts_stale_clients_when_max_exceeded(self):
        """Should evict oldest clients when max_clients is exceeded."""
        import time

        limiter = RateLimiter(max_requests=100, window_seconds=60, max_clients=3)

        # Add 5 different client keys
        now = time.monotonic()
        for i in range(5):
            limiter._requests[f"client-{i}"] = [now + i]

        limiter._evict_stale_clients(now + 10)

        # Should have at most 3 clients
        assert len(limiter._requests) <= 3
        # Newest clients should be kept
        assert "client-4" in limiter._requests
        assert "client-3" in limiter._requests

    def test_no_eviction_when_under_limit(self):
        """Should not evict when under max_clients."""
        import time

        limiter = RateLimiter(max_clients=100)
        now = time.monotonic()
        limiter._requests["client-1"] = [now]
        limiter._requests["client-2"] = [now]

        limiter._evict_stale_clients(now)
        assert len(limiter._requests) == 2
