"""Well written impersonation, judged by what it does and where it comes from. All made up.

Every message here is polished and free of mistakes, so nothing can be told from the writing.
"Announced" is what the watcher notifies: a danger flag, or a place in a danger pattern.

These are only the cases the contact check gets right today. Some scams it misses and some
honest replies-elsewhere it flags; docs/GUARD.md lists the kinds.
"""
from datetime import datetime, timedelta

import pytest

from kinsign.contact_patterns import find_patterns
from kinsign.contacts import Communication, KnownContact, Severity, build_profiles, check_all

NOW = datetime(2027, 1, 2, 12, 0)
DANA, DANA_PHONE = "dana.park@mailbox.example", "+12015550119"
SUPPLIER = "accounts@northfield-supplies.example"
BANK, BANK_PHONE = "alerts@firstharbor.example", "+12015550100"
STRANGER = "+12015550170"
BOOK = [
    KnownContact("Dana Park", (DANA,), (DANA_PHONE,), ("Dana",)),
    KnownContact("Northfield Supplies", (SUPPLIER,)),
    KnownContact("First Harbor Bank", (BANK,), (BANK_PHONE,)),
]


def message(id, address, body, channel="email", days=0, hours=0, direction="in", name="", subject="", reply_to=""):
    when = (NOW - timedelta(days=days, hours=hours)).isoformat(timespec="seconds")
    return Communication(
        id=id, channel=channel, direction=direction, address=address, body=body, when=when,
        display_name=name, subject=subject, reply_to=reply_to,
    )


def history():
    usual = [
        (DANA, "email", "Here are the photos from Sunday. It was lovely to see you."),
        (DANA_PHONE, "text", "Running ten minutes late, see you soon."),
        (SUPPLIER, "email", "Please find this month's invoice attached. Thank you for your order."),
        (BANK, "email", "Your monthly statement is ready to view in online banking."),
    ]
    out = []
    for k, (address, channel, body) in enumerate(usual):
        for j in range(5):
            out.append(message(f"h{k}.{j}", address, body, channel, days=30 + j * 3, hours=2))
            out.append(message(f"o{k}.{j}", address, "Thank you, got it.", channel, days=29 + j * 3,
                               hours=1, direction="out"))
    return out


def judge(*messages):
    profiles = build_profiles(history(), BOOK)
    results = check_all(messages, profiles)
    patterns = find_patterns(results, profiles)
    announced = {r.communication.id for r in results if r.severity is Severity.DANGER}
    announced |= {i for p in patterns if p.severity is Severity.DANGER for i in p.item_ids}
    flags = {r.communication.id: {f.code for f in r.flags} for r in results}
    return announced, flags, {p.code for p in patterns}


SCAMS = {
    "one letter off, new bank details": (
        message("s", "dana.parl@mailbox.example", name="Dana Park", subject="Updated bank details", body=(
            "Hi, I hope your week is going well. I have moved to a new bank, so could you use the new account "
            "details below for the next transfer? Account 00012345, sort code 00-11-22. Thank you so much.")),
        "lookalike_address",
    ),
    "supplier domain one character off": (
        message("s", "accounts@northfield-supp1ies.example", name="Northfield Supplies", subject="Change of account",
                body=("Good morning. Our banking details have changed. Please send this month's payment to the new "
                      "account shown on the attached letter. Kind regards, Accounts Team.")),
        "lookalike_address",
    ),
    "family member with a new phone": (
        message("s", STRANGER, channel="text", body=(
            "Hi Mum, it's Dana. My phone went in the sink, so this is my new number. "
            "Save it when you get a chance.")),
        "new_number_claim",
    ),
    "supplier with another reply address": (
        message("s", SUPPLIER, name="Northfield Supplies", subject="Payment schedule",
                reply_to="billing@northfield-payments.example", body=(
                    "Thank you for your continued business. Please reply to this message to confirm the "
                    "payment schedule for your next order.")),
        "reply_to_differs",
    ),
    "bank lookalike with its own number": (
        message("s", "security@firstharbor-alerts.example", name="First Harbor Bank", subject="Unusual activity",
                body=("We have noticed unusual activity on your account. Please call our fraud team on "
                      "(201) 555-0188 at your earliest convenience.")),
        "own_callback_number",
    ),
}


@pytest.mark.parametrize("scam, code", SCAMS.values(), ids=SCAMS)
def test_a_polished_scam_is_announced(scam, code):
    announced, flags, _ = judge(scam)
    assert "s" in announced and code in flags["s"]


def test_new_phone_then_money_the_next_day_is_announced_both_times():
    first = message("s1", STRANGER, channel="text", days=1, body=(
        "Hi Mum, it's Dana. My phone went in the sink, so this is my new number. Save it when you get a chance."))
    second = message("s2", STRANGER, channel="text", body=(
        "Sorry to ask, but could you send me $450 for a bill that is due this afternoon? I will pay you back "
        "on Friday."))
    announced, _, patterns = judge(first, second)
    assert {"s1", "s2"} <= announced and "setup_then_ask" in patterns


HONEST = {
    "lunch": message("h", DANA, name="Dana Park", subject="Lunch", body=(
        "Hi, I hope your week is going well. Are you still free for lunch on Saturday?")),
    "sharing a bill": message("h", DANA, name="Dana Park", body=(
        "Could you send me your half of the dinner when you have a moment? It came to $32.")),
    "new phone, same number": message("h", DANA_PHONE, channel="text", body=(
        "I finally got a new phone, same number. The camera is wonderful.")),
    "own direct line": message("h", DANA, name="Dana Park", body=(
        "I'm at the office today if you need me, the direct line is (201) 555-0133.")),
    "in a hurry": message("h", DANA, name="Dana Park", body=(
        "Could you let me know right away whether you can collect the parcel? The depot closes at five.")),
    "birthday gift card": message("h", DANA, name="Dana Park", body=(
        "Shall we get him a gift card for his birthday? I can buy it on Saturday.")),
    "invoice": message("h", SUPPLIER, name="Northfield Supplies", subject="Invoice 1042", body=(
        "Please find this month's invoice attached. Payment is due within 30 days to the usual account.")),
    "bank change announced carefully": message("h", SUPPLIER, name="Northfield Supplies", body=(
        "We are changing banks next month. We will send the new details by post, and please ring your usual "
        "contact before changing anything.")),
    "statement": message("h", BANK, name="First Harbor Bank", subject="Statement ready", body=(
        "Your monthly statement is ready. We will never ask you for your password or PIN by email.")),
    "the number on file": message("h", BANK, name="First Harbor Bank", body=(
        "Our branch hours change next week. If you have any questions, call us on (201) 555-0100.")),
    "another branch number": message("h", BANK, name="First Harbor Bank", body=(
        "Our new branch opens next week. You can reach the branch team on (201) 555-0155.")),
    "a shop not written to before": message("h", "orders@bookshop.example", name="The Bookshop", body=(
        "Your order has shipped and should arrive on Tuesday. Thank you for shopping with us.")),
}


@pytest.mark.parametrize("honest", HONEST.values(), ids=HONEST)
def test_a_polished_honest_message_is_not_flagged(honest):
    announced, flags, patterns = judge(honest)
    assert flags["h"] == set() and not announced and not patterns


# What the watcher itself announces, beyond the contact check's danger level.

class _Source:
    name = "made-up"

    def __init__(self):
        self.items = list(history())

    def read(self):
        return iter(self.items)


def announced_by_the_watcher(new):
    from kinsign.guard_watch import MessageWatcher

    source, shown = _Source(), []
    watcher = MessageWatcher(sources=[("Mail", source)], contacts=BOOK, notifier=shown.append)
    watcher.poll()  # the first read only sets the mark
    stamp = datetime.now().isoformat(timespec="seconds")
    source.items.insert(0, Communication(
        id=new.id, channel=new.channel, direction="in", address=new.address, body=new.body, when=stamp,
        display_name=new.display_name, subject=new.subject, reply_to=new.reply_to,
    ))
    watcher.poll()
    return shown


TAKEN_OVER = {
    "known address, gift cards and secrecy": message("t", DANA, name="Dana Park", body=(
        "I have a small favour to ask. Could you pick up three gift cards for a client and send me the codes? "
        "Please keep this between us for now, it is meant to be a surprise.")),
    "known number, gift cards and secrecy": message("t", DANA_PHONE, channel="text", body=(
        "Can you get some gift cards for me and send the codes? Don't tell anyone, I'll explain tonight.")),
    "a well-known company's address copied": message("t", "billing@paypa1-secure.example", name="PayPal", body=(
        "Your recent payment could not be processed. Please sign in and confirm your card details within 24 "
        "hours to avoid any interruption.")),
}


TAKEN_OVER.update({
    "fraud team with its own number, unrelated sender": message(
        "t", "service@secure-notices.example", name="Fraud Team", body=(
            "We have noticed unusual activity on your First Harbor account. Please call our fraud team on "
            "(201) 555-0188 at your earliest convenience.")),
    "fraud team text from a number not saved": message("t", STRANGER, channel="text", body=(
        "First Harbor Bank: we have noticed unusual activity. Please call our fraud team on (201) 555-0188 "
        "at your earliest convenience.")),
    "the bank's real address, but its own number": message("t", BANK, name="First Harbor Bank", body=(
        "We have noticed unusual activity on your account. Please call our fraud team on (201) 555-0188 at "
        "your earliest convenience.")),
    "account locked, with a link": message("t", "support@account-helpdesk.example", name="Streaming Service", body=(
        "Your account has been suspended. Please verify your account at https://account-helpdesk.example/restore "
        "to continue watching.")),
    "parcel held for a fee": message("t", STRANGER, channel="text", body=(
        "Your parcel is being held at our depot. A small redelivery fee is due: parcel-redelivery.example/pay")),
    "a new number, and no name": message("t", STRANGER, channel="text", body=(
        "Hello, it's me. I've had to change my number, this is the new one.")),
})


def test_money_asked_after_a_nameless_new_number_is_announced():
    from kinsign.guard_watch import MessageWatcher

    source, shown = _Source(), []
    watcher = MessageWatcher(sources=[("Messages", source)], contacts=BOOK, notifier=shown.append)
    watcher.poll()
    for id, body in (("n1", "Hello, it's me. I've had to change my number, this is the new one."),
                     ("n2", "Could you send me some money today? I'll explain later.")):
        stamp = datetime.now().isoformat(timespec="seconds")
        source.items.insert(0, Communication(id=id, channel="text", address=STRANGER, body=body, when=stamp))
        watcher.poll()
    assert len(shown) == 2 and "asks for money" in shown[1] and "explain later" not in shown[1]


@pytest.mark.parametrize("scam", TAKEN_OVER.values(), ids=TAKEN_OVER)
def test_the_watcher_announces_a_polished_scam_the_contact_check_only_warns_about(scam):
    shown = announced_by_the_watcher(scam)
    assert len(shown) == 1 and scam.body[:20] not in shown[0] and "gift cards for a client" not in shown[0]


QUIET = {
    "supplier, replies to billing at the same company": message(
        "q", SUPPLIER, name="Northfield Supplies", reply_to="billing@northfield-supplies.example",
        body="Please find this month's invoice attached. Replies go to our billing desk."),
    "bank, replies to no-reply at the same company": message(
        "q", BANK, name="First Harbor Bank", reply_to="no-reply@firstharbor.example",
        body="Your statement is ready to view in online banking."),
    "a real company's own address": message("q", "service@paypal.com", name="PayPal", body=(
        "Your receipt is ready to view in your account.")),
}


QUIET.update({
    "bank alert that sends you to your own card": message("q", "alerts@otherbank.example", name="Other Bank", body=(
        "We noticed unusual activity on your card. Please call the number on the back of your card.")),
    "bank alert with the number on file": message("q", BANK, name="First Harbor Bank", body=(
        "We have noticed unusual activity on your account. Please call us on (201) 555-0100.")),
    "bank statement with a link to its own site": message("q", BANK, name="First Harbor Bank", body=(
        "Your statement is ready. To keep your account safe, verify your details only at "
        "https://firstharbor.example/login and never by email.")),
    "delivery on its way": message("q", "+12015550141", channel="text", body=(
        "Your parcel from The Bookshop will arrive tomorrow between 9 and 1. Track it: post.example/t/88231")),
    "delivery, card left": message("q", "tracking@post.example", name="Post", body=(
        "We tried to deliver your parcel today. Choose a new day at https://post.example/redeliver, free of charge.")),
    "a code you asked for": message("q", "+12015550142", channel="text", body=(
        "Your First Harbor sign-in code is 481 223. We will never call you to ask for it.")),
    "a friend on file with a new phone": message("q", DANA_PHONE, channel="text", body=(
        "I've got a new phone at last. This is my new number for work too.")),
    "a plumber not saved, asking to be paid": message("q", "+12015550143", channel="text", body=(
        "Hi, it's Sam the plumber. The invoice for Tuesday is $180, you can pay by bank transfer when convenient.")),
    "news about scams": message("q", "news@dailypaper.example", name="Daily Paper", body=(
        "Police warn of texts claiming unusual activity on bank accounts. Never call a number in such a message.")),
})


@pytest.mark.parametrize("honest", QUIET.values(), ids=QUIET)
def test_the_watcher_stays_quiet_about_an_honest_one(honest):
    assert announced_by_the_watcher(honest) == []


def test_a_reply_address_at_another_company_is_still_announced():
    scam, _ = SCAMS["supplier with another reply address"]
    assert len(announced_by_the_watcher(scam)) == 1


def test_two_newsletters_that_link_to_the_same_site_are_not_announced():
    """Found on a real mailbox: this pattern fired on 52 of 200 messages, all of them bulk email."""
    from kinsign.guard_watch import MessageWatcher

    source, shown = _Source(), []
    watcher = MessageWatcher(sources=[("Mail", source)], contacts=BOOK, notifier=shown.append)
    watcher.poll()
    stamp = datetime.now().isoformat(timespec="seconds")
    for id, sender, reply in (("w1", "news@shop-one.example", "bounce@mailer.example"),
                              ("w2", "offers@shop-two.example", "bounce@mailer.example")):
        source.items.insert(0, Communication(
            id=id, channel="email", address=sender, reply_to=reply, when=stamp, subject="This week",
            body="This week's offers are here. Manage your preferences at https://mailer.example/prefs",
        ))
    watcher.poll()
    assert shown == []
