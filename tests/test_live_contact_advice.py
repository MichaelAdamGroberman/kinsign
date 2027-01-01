"""Checks the contact advice calls against the real Gemini API.

Skipped unless GEMINI_API_KEY is set and KINSIGN_LIVE=1, so an ordinary test run never
spends requests:  KINSIGN_LIVE=1 python -m pytest -q tests/test_live_contact_advice.py

A pass shows the requests are accepted. Silence says nothing about how good a transcript is.
"""
import io
import os
import wave

import pytest

from kinsign.config import load_settings
from kinsign.contact_advice import advise, hear_voicemail
from kinsign.contacts import Advice, Communication, KnownContact, build_profiles, check
from kinsign.gemini import GeminiModel

pytestmark = pytest.mark.skipif(
    not os.environ.get("GEMINI_API_KEY") or os.environ.get("KINSIGN_LIVE") != "1",
    reason="live Gemini checks need GEMINI_API_KEY and KINSIGN_LIVE=1",
)


@pytest.fixture(scope="module")
def model():
    return GeminiModel(load_settings())


def test_advice_on_a_fake_message(model):
    contact = KnownContact("Dana Park", phones=("+1 201 555 0119",))
    history = [
        Communication(id="h1", channel="text", address="+1 201 555 0119", body="See you at lunch on Sunday, love D"),
    ]
    profiles = build_profiles(history, [contact])
    message = Communication(
        id="n1", channel="text", address="+1 201 555 0190",
        body="Hi, it's Dana. This is my new number. Send $500 in gift cards right away.",
    )
    advice = advise(check(message, profiles), profiles["dana park"], model)
    assert isinstance(advice, Advice)


def test_one_second_of_silence_is_read(model):
    sound = io.BytesIO()
    with wave.open(sound, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(16000)
        out.writeframes(b"\0\0" * 16000)
    item = hear_voicemail(sound.getvalue(), "audio/wav", model, "+1 201 555 0191")
    assert isinstance(item, Communication) and item.channel == "voice"
