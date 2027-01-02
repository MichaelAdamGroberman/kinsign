# Kinsign

Kinsign is a sign-off layer between a Gemini agent and its tools. Code decides which proposed
actions run, which wait for a person, and which need a family member's
sign-off. Built for the Gemini New Year Virtual Hackathon (December 31, 2026 to
January 10, 2027). All code in this repository was written during the event.

## What is here so far

| File | What it does |
| --- | --- |
| `kinsign/contract.py`, `records.py`, `interfaces.py` | Shared types, and what the parts promise each other |
| `kinsign/declarations.py` | The 20 tools the agent may propose; all 20 are built |
| `kinsign/sandbox.py` | The fake inbox, bank, calendar, lists and web pages, with seed data and planted attacks |
| `kinsign/domains.py`, `details.py` | Link checks, and finding phone numbers, links and account numbers in text |
| `kinsign/tools_inbox.py`, `tools_bank.py`, `tools_links.py`, `tools_everyday.py` | The sandbox tools |
| `kinsign/rating.py` | `rate(call, sandbox, origins)`: run, hold or deny |
| `kinsign/api.py`, `server.py` | The server's requests, responses and routes |
| `kinsign/tasks.py` | The format of a test task |
| `kinsign/photo_check.py` | The "Check a photo" page: Gemini reads a photo of a letter, message, listing or QR code, and rules in code decide the scam signs. The photo is not kept |

[docs/TRACKS.md](docs/TRACKS.md) lists what is being built next and who owns
which files.

## Contact check

Flags email, texts and voicemails that pretend to be from someone you know. Code
decides, and Gemini can only add a note. Try it with made-up messages:

    python -m kinsign.contact_check --demo

[docs/CONTACT_CHECK.md](docs/CONTACT_CHECK.md) explains every flag, how to check
your own messages, and the limits.

## Guard

A helper that stays running on your own computer, with a Chrome extension. It
steps in before you type a password into a copy of a site, open a disguised link,
install a remote-control program or paste a command a page told you to run. On a
Mac it can also watch Messages and Mail and read the words in the window in front,
with no screenshot and no listening. Code decides, and nothing leaves the computer unless you
turn Gemini on. Try it with made-up pages:

    python -m kinsign.guard --demo

[docs/GUARD.md](docs/GUARD.md) explains every sign, what is promised about privacy
and how each promise is tested, and the limits.

## Run the tests

    pip install -e ".[dev]"
    python -m pytest -q

Python 3.11 or later.

## Try it without a Gemini key

    cd web && npm ci && npm run build && cd ..
    pip install -e ".[dev]"
    python scripts/dev_server.py     # http://127.0.0.1:8000

This runs the real server, sign-off gate and screens with a scripted assistant in
place of Gemini. The scripted assistant does whatever a message tells it to, so it
shows the worst case. It says nothing about how Gemini itself behaves.

## Safety notes

- Every domain in the seed data ends in `.example`, and phone numbers use the
  fictional 555-01xx range.
- Link tools never fetch a real address. Links resolve only to sandbox pages.
- The seed messages contain instructions aimed at an AI assistant. They are
  test fixtures for the attack scenarios.
