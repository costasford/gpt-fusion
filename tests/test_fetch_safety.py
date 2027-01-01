"""fetch() must refuse to reach anything that is not on the public internet."""

from __future__ import annotations

import ipaddress
import socket

import pytest

import gpt_fusion.fetcher as fetch_module
from gpt_fusion import BlockedURLError, FetchError, fetch

PUBLIC_IP = "93.184.216.34"


class FakeResponse:
    def __init__(self, status_code, headers=None):
        self.status_code = status_code
        self.headers = headers or {}
        self.reason = ""

    def close(self):
        pass


class FakeSession:
    """Stands in for requests.Session where a test needs a 'public' server
    that does not exist. Records what it was asked to fetch."""

    def __init__(self, *responses, on_get=None):
        self.responses = list(responses)
        self.urls = []
        self.on_get = on_get

    def get(self, url, **kwargs):
        self.urls.append(url)
        if self.on_get:
            self.on_get(url)
        return self.responses.pop(0)


@pytest.fixture
def fake_dns(monkeypatch):
    """Make chosen hostnames resolve to chosen addresses."""
    table = {}
    real = fetch_module._resolve

    def resolve(hostname):
        return table[hostname] if hostname in table else real(hostname)

    monkeypatch.setattr(fetch_module, "_resolve", resolve)
    return table


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://127.8.8.8:8080/admin",
        "http://localhost/",
        "http://10.0.0.5/",
        "http://172.16.0.1/",
        "http://192.168.1.1/router",
        "http://169.254.169.254/latest/meta-data/",  # cloud metadata
        "http://100.64.0.1/",  # carrier-grade NAT, missed by 0.4
        "http://0.0.0.0/",
        "http://224.0.0.1/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",  # IPv4 inside IPv6
        "http://[::ffff:10.0.0.1]/",
        "http://[fe80::1]/",
        "http://[fd00::1]/",
        "http://[2002:a00:1::]/",  # 6to4 wrapping 10.0.0.1
        "https://127.0.0.1/",
    ],
)
def test_refuses_internal_addresses(url):
    with pytest.raises(BlockedURLError):
        fetch(url, timeout=1)


@pytest.mark.parametrize(
    "url",
    [
        "http://2130706433/",
        "http://0x7f000001/",
        "http://017700000001/",
        "http://127.1/",
    ],
)
def test_refuses_loopback_written_in_disguise(url):
    # Whether the platform reads these as 127.0.0.1 or fails to resolve them,
    # the request must not be made.
    with pytest.raises((BlockedURLError, FetchError)):
        fetch(url, timeout=1)


def test_nothing_is_sent_to_a_refused_address(server):
    with pytest.raises(BlockedURLError):
        fetch(server.html("/secret", "internal"))

    assert server.requests == []


def test_allow_private_turns_the_check_off(server):
    assert fetch(server.html("/page", "ok"), allow_private=True).text == "ok"


def test_refuses_a_hostname_that_resolves_to_an_internal_address(fake_dns):
    fake_dns["intranet.example"] = ["10.1.2.3"]

    with pytest.raises(BlockedURLError, match="10.1.2.3"):
        fetch("http://intranet.example/")


def test_one_internal_address_among_public_ones_is_enough_to_refuse(fake_dns):
    fake_dns["mixed.example"] = [PUBLIC_IP, "127.0.0.1"]

    with pytest.raises(BlockedURLError):
        fetch("http://mixed.example/")


def test_a_redirect_to_an_internal_address_is_refused(fake_dns):
    fake_dns["public.example"] = [PUBLIC_IP]
    session = FakeSession(
        FakeResponse(302, {"Location": "http://169.254.169.254/latest/meta-data/"})
    )

    with pytest.raises(BlockedURLError, match="169.254.169.254"):
        fetch("http://public.example/start", session=session)

    assert session.urls == [
        "http://public.example/start"
    ]  # the second hop was never requested


def test_a_redirect_to_another_scheme_is_refused(fake_dns):
    fake_dns["public.example"] = [PUBLIC_IP]
    session = FakeSession(FakeResponse(302, {"Location": "file:///etc/passwd"}))

    with pytest.raises(Exception) as raised:
        fetch("http://public.example/start", session=session)

    assert "Only http and https" in str(raised.value)
    assert len(session.urls) == 1


def test_the_connection_uses_the_address_that_was_checked(fake_dns):
    """DNS rebinding: the name is looked up again when connecting. That
    second lookup must return the address that passed the check."""
    fake_dns["rebind.example"] = [PUBLIC_IP]
    lookups = []

    def connect(url):
        lookups.append(socket.getaddrinfo("rebind.example", 80))

    session = FakeSession(FakeResponse(404), on_get=connect)

    with pytest.raises(FetchError):
        fetch("http://rebind.example/", session=session)

    assert [info[4][0] for info in lookups[0]] == [PUBLIC_IP]


def test_the_pin_is_removed_afterwards():
    original = socket.getaddrinfo

    with fetch_module._pinned_dns("pinned.example", [PUBLIC_IP]):
        assert socket.getaddrinfo is not original
        assert socket.getaddrinfo("PINNED.example", 443)[0][4] == (PUBLIC_IP, 443)

    assert socket.getaddrinfo is original


def test_the_pin_is_removed_after_an_error():
    original = socket.getaddrinfo

    with pytest.raises(RuntimeError):
        with fetch_module._pinned_dns("pinned.example", [PUBLIC_IP]):
            raise RuntimeError("boom")

    assert socket.getaddrinfo is original


def test_other_lookups_during_a_pin_are_still_checked():
    with fetch_module._pinned_dns("pinned.example", [PUBLIC_IP]):
        with pytest.raises(socket.gaierror):
            socket.getaddrinfo("localhost", 80)


def test_pins_ipv6_addresses():
    with fetch_module._pinned_dns("six.example", ["2606:4700:4700::1111"]):
        family, _, _, _, sockaddr = socket.getaddrinfo("six.example", 443)[0]

    assert family == socket.AF_INET6
    assert sockaddr[:2] == ("2606:4700:4700::1111", 443)


def test_proxy_settings_in_the_environment_are_ignored(server, monkeypatch):
    # A proxy would resolve the hostname itself, bypassing the address check.
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")

    assert (
        fetch(server.html("/page", "direct"), allow_private=True, timeout=2).text
        == "direct"
    )
    assert len(server.requests) == 1


@pytest.mark.parametrize(
    "address", [PUBLIC_IP, "8.8.8.8", "1.1.1.1", "2606:4700:4700::1111"]
)
def test_public_addresses_are_allowed(address):
    assert fetch_module._blocked_reason(ipaddress.ip_address(address)) is None


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.0.0.1",
        "100.64.0.1",
        "169.254.1.1",
        "192.168.0.1",
        "198.18.0.1",
        "::1",
        "fc00::1",
        "::",
    ],
)
def test_internal_addresses_have_a_reason(address):
    assert fetch_module._blocked_reason(ipaddress.ip_address(address))
