"""AC3 (#138, ADR 0268): the pure outbound-URL guard every AG4 connector URL passes."""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable

import pytest

from app.core.url_guard import UnsafeUrlError, check_outbound_url, resolve_outbound_url

PARTNER = "https://partner.example.com/mcp"


@pytest.mark.parametrize(
    ("url", "code"),
    [
        ("http://partner.example.com/mcp", "scheme"),
        ("ftp://partner.example.com/mcp", "scheme"),
        ("partner.example.com/mcp", "scheme"),
        ("https://", "invalid"),
        ("https://partner.example.com:99999/mcp", "invalid"),
        ("https://user:pw@x.example", "credentials"),
        ("https://user@x.example", "credentials"),
        ("https://localhost/", "private"),
        ("https://LOCALHOST./", "private"),
        ("https://api.localhost/", "private"),
        ("https://printer.local/", "private"),
        ("https://vault.corp.internal/", "private"),
        ("https://metadata.google.internal/computeMetadata/v1/", "private"),
        ("https://10.1.2.3/", "private"),
        ("https://172.16.0.1/", "private"),
        ("https://172.31.255.254/", "private"),
        ("https://192.168.1.1/", "private"),
        ("https://127.0.0.1/", "private"),
        ("https://169.254.169.254/latest", "private"),
        ("https://100.64.0.1/", "private"),
        ("https://0.0.0.0/", "private"),
        ("https://[::1]/", "private"),
        ("https://[fc00::1]/", "private"),
        ("https://[fd12:3456::1]/", "private"),
        ("https://[fe80::1]/", "private"),
        ("https://[::ffff:127.0.0.1]/", "private"),
        ("https://[::ffff:10.0.0.1]/", "private"),
    ],
)
def test_ac3_refuses(url: str, code: str) -> None:
    with pytest.raises(UnsafeUrlError) as caught:
        check_outbound_url(url)
    assert caught.value.code == code
    assert isinstance(caught.value, ValueError)


@pytest.mark.parametrize(
    ("url", "kwargs"),
    [
        (PARTNER, {}),
        (f"  {PARTNER}  ", {}),
        (PARTNER, {"resolve": lambda host: ["93.184.216.34"]}),
        ("https://93.184.216.34:8443/a2a", {}),
        ("https://[2606:4700:4700::1111]/", {}),
        # Development and tests only: http and private targets.
        ("http://localhost:8080/mcp", {"allow_private": True}),
        ("https://10.0.0.5/", {"allow_private": True, "resolve": lambda host: ["10.0.0.5"]}),
    ],
)
def test_ac3_accepts(url: str, kwargs: dict[str, object]) -> None:
    assert check_outbound_url(url, **kwargs) == url.strip()  # type: ignore[arg-type]


def test_ac3_accepts_without_a_resolver() -> None:
    assert check_outbound_url(PARTNER) == PARTNER


@pytest.mark.parametrize(
    ("addresses", "code"),
    [
        (["10.0.0.5"], "private"),
        (["93.184.216.34", "127.0.0.1"], "private"),
        (["169.254.169.254"], "private"),
        (["::ffff:192.168.0.1"], "private"),
        (["not-an-ip"], "private"),
        ([], "unresolved"),
    ],
)
def test_ac3_resolver(addresses: list[str], code: str) -> None:
    seen: list[str] = []

    def resolve(host: str) -> Iterable[str]:
        seen.append(host)
        return addresses

    with pytest.raises(UnsafeUrlError) as caught:
        check_outbound_url("https://card.buyer.example/agent.json", resolve=resolve)
    assert caught.value.code == code
    assert seen == ["card.buyer.example"]


def test_ac3_resolver_accepts_public_addresses() -> None:
    hosts: list[str] = []

    def resolve(host: str) -> Iterable[str]:
        hosts.append(host)
        return iter(["93.184.216.34", "2606:2800:220:1:248:1893:25c8:1946"])

    assert check_outbound_url("https://Partner.Example.com./mcp", resolve=resolve)
    assert hosts == ["partner.example.com"]


def test_ac3_ip_literal_is_not_resolved() -> None:
    def resolve(host: str) -> Iterable[str]:
        raise AssertionError("an IP literal needs no lookup")

    assert check_outbound_url("https://93.184.216.34/", resolve=resolve)


# Disguised loopback, metadata and internal hosts that a validator sees without DNS (security
# review of #138). Each is refused with and without a resolver, and the resolver is never asked.
DISGUISED = [
    ("https://2130706433/", "invalid"),
    ("https://0x7f.1/", "invalid"),
    ("https://0x7f000001/", "invalid"),
    ("https://017700000001/", "invalid"),
    ("https://127.1/", "invalid"),
    ("https://10.1/", "invalid"),
    ("https://partner.example.123/", "invalid"),
    ("https://\u24dbocalhost/", "private"),
    ("https://localhost\u3002/", "private"),
    ("https://LOCALHOST\uff0e/", "private"),
    ("https://metadata/", "private"),
    ("https://metadata./", "private"),
    ("https://intranet/", "private"),
    ("https://metadata.google.internal./", "private"),
    ("https://[::ffff:127.0.0.1]/", "private"),
    ("https://[::ffff:169.254.169.254]/", "private"),
    ("https://[::1]/", "private"),
    ("https://0.0.0.0/", "private"),
    ("https://169.254.169.254/latest/meta-data/", "private"),
    ("https://good.com@127.0.0.1/", "credentials"),
    ("https://a..example.com/", "invalid"),
    ("https://-bad.example.com/", "invalid"),
]


@pytest.mark.parametrize(("url", "code"), DISGUISED)
def test_ac3_refuses_disguised_hosts(url: str, code: str) -> None:
    with pytest.raises(UnsafeUrlError) as caught:
        check_outbound_url(url)
    assert caught.value.code == code

    def resolve(host: str) -> Iterable[str]:
        raise AssertionError(f"{host} must be refused before any lookup")

    with pytest.raises(UnsafeUrlError) as caught:
        resolve_outbound_url(url, resolver=resolve)
    assert caught.value.code == code


def test_ac3_idna_host_is_normalised_before_lookup() -> None:
    hosts: list[str] = []

    def resolve(host: str) -> Iterable[str]:
        hosts.append(host)
        return ["93.184.216.34"]

    url = "https://B\u00fccher.Example\u3002/mcp"
    assert check_outbound_url(url) == url
    assert resolve_outbound_url(url, resolver=resolve)[0] == url
    assert hosts == ["xn--bcher-kva.example"]


def test_ac3_resolve_returns_the_addresses_it_checked() -> None:
    calls: list[str] = []

    def resolve(host: str) -> Iterable[str]:
        calls.append(host)
        return ["93.184.216.34", "2606:2800:220:1:248:1893:25c8:1946", "93.184.216.34"]

    url, addresses = resolve_outbound_url(f"  {PARTNER}  ", resolver=resolve)
    assert url == PARTNER
    # Each address once, in the resolver's order; the name was resolved exactly once.
    assert addresses == (
        ipaddress.ip_address("93.184.216.34"),
        ipaddress.ip_address("2606:2800:220:1:248:1893:25c8:1946"),
    )
    assert calls == ["partner.example.com"]


def test_ac3_resolve_an_ip_literal_returns_it_without_lookup() -> None:
    def resolve(host: str) -> Iterable[str]:
        raise AssertionError("an IP literal needs no lookup")

    assert resolve_outbound_url("https://93.184.216.34:8443/a2a", resolver=resolve) == (
        "https://93.184.216.34:8443/a2a",
        (ipaddress.ip_address("93.184.216.34"),),
    )


@pytest.mark.parametrize(
    ("addresses", "code"),
    [
        (["10.0.0.5"], "private"),
        (["93.184.216.34", "127.0.0.1"], "private"),
        (["::ffff:127.0.0.1"], "private"),
        (["0.0.0.0"], "private"),  # noqa: S104 - an address the resolver returned
        (["garbage"], "private"),
        ([], "unresolved"),
    ],
)
def test_ac3_resolve_refuses_unsafe_answers(addresses: list[str], code: str) -> None:
    with pytest.raises(UnsafeUrlError) as caught:
        resolve_outbound_url(PARTNER, resolver=lambda host: addresses)
    assert caught.value.code == code


def test_ac3_resolve_allow_private_for_development() -> None:
    url, addresses = resolve_outbound_url(
        "http://localhost:8080/mcp", resolver=lambda host: ["127.0.0.1"], allow_private=True
    )
    assert url == "http://localhost:8080/mcp"
    assert addresses == (ipaddress.ip_address("127.0.0.1"),)
