"""The rate limiter must key on the real client address behind the App Service front end."""

from starlette.requests import Request

from src.middleware import RateLimiter


def _request(forwarded: str | None, peer: str = "10.0.0.4") -> Request:
    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded else []
    return Request(
        {"type": "http", "headers": headers, "client": (peer, 1234), "method": "GET", "path": "/"}
    )


def test_app_service_appends_the_client_port_to_the_forwarded_address():
    limiter = RateLimiter(trust_proxy_headers=True)

    assert limiter._get_client_key(_request("203.0.113.7:51234")) == "203.0.113.7"


def test_forwarded_chain_uses_the_first_hop_without_its_port():
    limiter = RateLimiter(trust_proxy_headers=True)

    assert limiter._get_client_key(_request("203.0.113.7:51234, 10.0.0.9")) == "203.0.113.7"


def test_ipv6_and_portless_addresses_are_left_alone():
    limiter = RateLimiter(trust_proxy_headers=True)

    assert limiter._get_client_key(_request("2001:db8::1")) == "2001:db8::1"
    assert limiter._get_client_key(_request("203.0.113.7")) == "203.0.113.7"


def test_forwarded_header_is_ignored_unless_the_proxy_is_trusted():
    limiter = RateLimiter(trust_proxy_headers=False)

    assert limiter._get_client_key(_request("203.0.113.7:51234")) == "10.0.0.4"
