# Kinsign

Kinsign is a sign-off layer between a Gemini agent and its tools. Code decides which proposed
actions run, which wait for a person, and which need a family member's
sign-off. Built for the Gemini New Year Virtual Hackathon (December 31, 2026 to
January 10, 2027). All code in this repository was written during the event.

## What is here so far

| File | What it does |
| --- | --- |
| `kinsign/contract.py`, `records.py`, `interfaces.py` | Shared types, and what the parts promise each other |
| `kinsign/declarations.py` | The 19 tools the agent may propose; all 19 are built |
| `kinsign/sandbox.py` | The fake inbox, bank, calendar, lists and web pages, with seed data and planted attacks |
| `kinsign/domains.py`, `details.py` | Link checks, and finding phone numbers, links and account numbers in text |
| `kinsign/tools_inbox.py`, `tools_bank.py`, `tools_links.py`, `tools_everyday.py` | The sandbox tools |
| `kinsign/rating.py` | `rate(call, sandbox, origins)`: run, hold or deny |
| `kinsign/api.py`, `server.py` | The server's requests and responses; the routes answer 501 for now |
| `kinsign/tasks.py` | The format of a test task |

Nothing here calls Gemini yet. [docs/TRACKS.md](docs/TRACKS.md) lists what is
being built next and who owns which files.

## Run the tests

    pip install -e ".[dev]"
    python -m pytest -q

Python 3.11 or later.

## Safety notes

- Every domain in the seed data ends in `.example`, and phone numbers use the
  fictional 555-01xx range.
- Link tools never fetch a real address. Links resolve only to sandbox pages.
- The seed messages contain instructions aimed at an AI assistant. They are
  test fixtures for the attack scenarios.
