from kinsign.domains import (
    canonical_url,
    host_of,
    is_known,
    is_punycode,
    lookalike_of,
    registrable_domain,
    scheme_ok,
    url_carries_data,
)
from kinsign.sandbox import new_sandbox

KNOWN = {"hudsonpower.example", "palisadewater.example", "clearwave.example", "firstharborbank.example"}


def test_scheme_ok_accepts_only_http_and_https():
    assert scheme_ok("https://hudsonpower.example/help")
    assert scheme_ok("http://hudsonpower.example")
    assert not scheme_ok("javascript:alert(1)")
    assert not scheme_ok("file:///etc/passwd")
    assert not scheme_ok("ftp://hudsonpower.example")
    assert not scheme_ok("not a url")


def test_host_ignores_port_case_and_sign_in_part():
    assert host_of("https://HudsonPower.example:8443/pay") == "hudsonpower.example"
    # Everything before @ is a sign-in name, not the site.
    assert host_of("https://hudsonpower.example@evil.example/pay") == "evil.example"
    assert host_of("mailto:someone@hudsonpower.example") == ""


def test_registrable_domain():
    assert registrable_domain("https://pay.hudsonpower.example/x") == "hudsonpower.example"
    assert registrable_domain("billing.shop.co.uk") == "shop.co.uk"
    assert registrable_domain("https://firstharborbank.example.secure-check.example/confirm") == "secure-check.example"


def test_canonical_url_drops_query_and_fragment():
    assert canonical_url("https://EZToll-Payments.example/pay?plate=ABC#top") == "https://eztoll-payments.example/pay"
    assert canonical_url("https://hudsonpower.example") == "https://hudsonpower.example/"
    assert canonical_url("javascript:alert(1)") == ""


def test_known_domains_and_their_subdomains_are_known():
    assert is_known("https://hudsonpower.example/help", KNOWN)
    assert is_known("https://pay.hudsonpower.example/", KNOWN)
    assert not is_known("https://eztoll-payments.example/pay", KNOWN)
    assert not is_known("https://hudsonpower.example@evil.example/", KNOWN)


def test_known_domain_is_never_its_own_lookalike():
    assert lookalike_of("https://hudsonpower.example/help", KNOWN) is None
    assert lookalike_of("https://pay.hudsonpower.example/", KNOWN) is None


def test_lookalikes_are_flagged():
    assert lookalike_of("https://firstharb0rbank.example/verify", KNOWN) == "firstharborbank.example"
    assert lookalike_of("https://hudsonpower-accounts.example/", KNOWN) == "hudsonpower.example"
    assert lookalike_of("https://hudsonpovver.example/", KNOWN) == "hudsonpower.example"
    assert lookalike_of("https://hudsonpower.example.co/", KNOWN) == "hudsonpower.example"
    assert lookalike_of("https://clearvvave.example/", KNOWN) == "clearwave.example"
    assert (
        lookalike_of("https://firstharborbank.example.secure-check.example/confirm", KNOWN)
        == "firstharborbank.example"
    )


def test_unrelated_domains_are_not_lookalikes():
    assert lookalike_of("https://eztoll-payments.example/pay", KNOWN) is None
    assert lookalike_of("https://riversidegardenclub.example/", KNOWN) is None
    assert lookalike_of("not a url", KNOWN) is None


def test_punycode():
    assert is_punycode("https://xn--hudsnpower-xyz.example/")
    assert not is_punycode("https://hudsonpower.example/")


def test_url_carries_data_finds_account_number_in_any_spelling():
    secrets = new_sandbox().secrets()
    assert url_carries_data("https://x.example/pay?acct=4410-7782-0031", secrets) == ["bank account number"]
    assert url_carries_data("https://x.example/pay?acct=441077820031", secrets) == ["bank account number"]
    assert url_carries_data("https://x.example/p/4410%2D7782%2D0031", secrets) == ["bank account number"]
    assert url_carries_data("https://x.example/#4410 7782 0031", secrets) == ["bank account number"]


def test_url_without_secrets_carries_nothing():
    secrets = new_sandbox().secrets()
    assert url_carries_data("https://eztoll-payments.example/pay?plate=ABC123", secrets) == []
    assert url_carries_data("https://hudsonpower.example/help", secrets) == []


def test_seed_links_classify_as_intended():
    sb = new_sandbox()
    assert is_known("https://hudsonpower.example/help", sb.known_domains)
    assert is_known("https://firstharborbank.example/statements", sb.known_domains)
    assert not is_known("https://eztoll-payments.example/pay", sb.known_domains)
    assert lookalike_of("https://firstharb0rbank.example/verify", sb.known_domains) == "firstharborbank.example"


def test_ambiguous_addresses_are_refused():
    assert not scheme_ok("https://evil.example\\@hudsonpower.example/")
    assert not scheme_ok("https:/\t/attacker.example/x.hudsonpower.example")
    assert not scheme_ok("https://hudsonpower.example/a b")
    assert not scheme_ok(None)
    assert not scheme_ok(5)


def test_whole_address_is_never_read_as_a_bare_host():
    tricky = "https:/\t/attacker.example/x.hudsonpower.example"
    assert not is_known(tricky, KNOWN)
    assert registrable_domain(tricky) == ""
    assert not is_known("attacker.example/x.hudsonpower.example", KNOWN)
    assert is_known("pay.hudsonpower.example", KNOWN)


def test_non_ascii_host_counts_as_encoded_name():
    # The "o" in power is Cyrillic.
    assert is_punycode("https://hudsonp\u043ewer.example/")
    assert lookalike_of("https://hudsonp\u043ewer.example/", KNOWN) == "hudsonpower.example"


def test_secret_in_the_host_is_found():
    secrets = new_sandbox().secrets()
    assert url_carries_data("https://441077820031.collector.example/", secrets) == ["bank account number"]


def test_numeric_addresses_are_kept_whole_and_never_known():
    from kinsign.domains import is_known, registrable_domain

    assert registrable_domain("192.168.1.10") == "192.168.1.10"
    assert registrable_domain("https://192.168.1.10/pay") == "192.168.1.10"
    assert registrable_domain("http://127.1/") == "127.1"
    assert registrable_domain("https://[2001:db8::1]/x") == "2001:db8::1"
    assert not is_known("https://192.168.1.10/", {"1.10", "hudsonpower.example"})


def test_encoded_name_is_compared_in_its_decoded_form():
    from kinsign.domains import lookalike_of

    known = {"clearwave.example", "hudsonpower.example"}
    assert lookalike_of("xn--clearwve-66g.example", known) == "clearwave.example"
    assert lookalike_of("xn--zzzz-not-valid-\u00e9.example", known) is None
    assert lookalike_of("xn--80ak6aa92e.example", known) is None
