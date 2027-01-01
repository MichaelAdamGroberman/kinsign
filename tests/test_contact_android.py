"""Reading an Android SMS export. Every export here is written in the test."""
from datetime import timedelta, timezone

import pytest

from kinsign import contact_android
from kinsign.contact_android import AndroidSmsConnector, parse_sms_xml
from kinsign.contacts import Communication, ConnectorError

PLUS_ONE = timezone(timedelta(hours=1))
NOT_A_BACKUP = "This does not look like an SMS Backup & Restore file"


def sms(kind="1", address="+1 201 555 0190", body="hello", name="Dana Park", date="1767225600000"):
    return f'<sms protocol="0" address="{address}" date="{date}" type="{kind}" body="{body}" contact_name="{name}" />'


def export(*entries):
    return ("<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>\n"
            f'<smses count="{len(entries)}">{"".join(entries)}</smses>').encode()


def read(data, tz=timezone.utc):
    return list(parse_sms_xml(data, tz=tz))


def test_received_and_sent_messages_are_read():
    first, second = read(export(sms(), sms(kind="2", body="on my way", date="1767229200500")))
    assert first == Communication(
        id="sms:1", channel="text", direction="in", display_name="Dana Park", address="+1 201 555 0190",
        when="2026-01-01T00:00:00", body="hello", source="android_sms",
    )
    assert (second.id, second.direction, second.body, second.when) == (
        "sms:2", "out", "on my way", "2026-01-01T01:00:00")


def test_the_time_is_given_in_the_asked_zone():
    assert read(export(sms()), tz=PLUS_ONE)[0].when == "2026-01-01T01:00:00"


def test_no_zone_means_this_machine():
    assert len(list(parse_sms_xml(export(sms())))[0].when) == 19


@pytest.mark.parametrize("date", ["", "null", "soon", "9" * 30])
def test_a_bad_date_gives_no_time(date):
    assert read(export(sms(date=date)))[0].when == ""


def test_an_unknown_or_missing_name_is_left_empty():
    missing = '<sms address="5550191" date="0" type="1" body="hi" />'
    assert [m.display_name for m in read(export(sms(name="(Unknown)"), missing))] == ["", ""]


def test_drafts_and_other_types_are_skipped():
    found = read(export(sms(kind="3"), sms(kind="5"), sms(kind=""), sms()))
    assert [m.id for m in found] == ["sms:4"]


def test_picture_messages_are_skipped():
    mms = '<mms address="5550192" date="0"><parts><part ct="text/plain" text="hi" /></parts></mms>'
    assert [m.id for m in read(export(mms, sms()))] == ["sms:1"]


def test_an_empty_export_has_no_messages():
    assert read(b"<smses/>") == []


@pytest.mark.parametrize("written", ["&#55357;&#56832;", "&#xD83D;&#xDE00;"])
def test_an_emoji_written_as_two_halves_is_joined(written):
    assert read(export(sms(body=f"ok {written}!")))[0].body == "ok \U0001F600!"


def test_the_ends_of_the_surrogate_ranges_are_joined():
    body = read(export(sms(body="&#55296;&#56320;&#56319;&#57343;")))[0].body
    assert body == "\U00010000\U0010FFFF"


@pytest.mark.parametrize("written", ["&#55357;", "&#56832;", "&#xD800;", "&#57343;"])
def test_half_an_emoji_becomes_the_unknown_mark(written):
    assert read(export(sms(body=f"a{written}b")))[0].body == "a\ufffdb"


def test_characters_next_to_the_surrogate_range_are_unchanged():
    assert read(export(sms(body="&#55295;&#57344;")))[0].body == "\ud7ff\ue000"


def test_text_that_only_looks_like_a_reference_is_unchanged():
    assert read(export(sms(body="&amp;#55357;")))[0].body == "&#55357;"


@pytest.mark.parametrize("data", [
    b'<!DOCTYPE smses [<!ENTITY a "aaaa">]><smses><sms type="1" body="&a;" /></smses>',
    b"<!DOCTYPE smses><smses/>",
    b'<!ENTITY a "b"><smses/>',
    '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE smses [<!ENTITY a "aaaa">]><smses/>'.encode("utf-16"),
    b"<smses><sms",
    b'<?xml version="1.0" encoding="no-such-code"?><smses/>',
    b"",
    b"not xml at all",
    b"<calls/>",
])
def test_anything_else_is_refused_in_plain_words(data):
    with pytest.raises(ConnectorError) as caught:
        read(data)
    assert str(caught.value) == NOT_A_BACKUP
    assert caught.value.__context__ is None


def test_too_much_data_is_refused(monkeypatch):
    monkeypatch.setattr(contact_android, "_MAX_BYTES", 10)
    with pytest.raises(ConnectorError, match="too large"):
        read(export(sms()))


def test_the_connector_reads_a_file_and_leaves_it_alone(tmp_path):
    path = tmp_path / "sms.xml"
    path.write_bytes(export(sms()))
    path.chmod(0o400)
    connector = AndroidSmsConnector(str(path), tz=timezone.utc)
    assert connector.name == "android_sms"
    assert [m.body for m in connector.read()] == ["hello"]
    assert path.read_bytes() == export(sms())


def test_the_connector_refuses_a_file_that_is_too_big(tmp_path, monkeypatch):
    path = tmp_path / "sms.xml"
    path.write_bytes(export(sms()))
    monkeypatch.setattr(contact_android, "_MAX_BYTES", 10)
    with pytest.raises(ConnectorError, match="too large"):
        list(AndroidSmsConnector(str(path)).read())


def test_a_missing_file_is_reported_in_plain_words(tmp_path):
    with pytest.raises(ConnectorError) as caught:
        list(AndroidSmsConnector(str(tmp_path / "gone.xml")).read())
    assert str(caught.value) == "Could not read the SMS backup file"
    assert caught.value.__context__ is None
