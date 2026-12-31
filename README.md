# Kinsign

Kinsign is a sign-off layer between a Gemini agent and its tools. Code decides which proposed
actions run, which wait for a person, and which need a family member's
sign-off. Built for the Gemini New Year Virtual Hackathon (December 31, 2026 to
January 10, 2027). All code in this repository was written during the event.

## What is here so far

| File | What it does |
| --- | --- |
| `kinsign/contract.py` | Shared types: levels, decisions, tool declarations, ratings |
| `kinsign/declarations.py` | The 14 tools the agent may propose, in the Gemini API's shape |
| `kinsign/sandbox.py` | The fake inbox, bank and web pages, with seed data and planted attacks |
| `kinsign/domains.py` | Link checks: known domains, lookalikes, account details in an address |
| `kinsign/tools_inbox.py`, `tools_bank.py`, `tools_links.py` | The sandbox tools |
| `kinsign/rating.py` | `rate(call, sandbox, origins)`: run, hold or deny |

Nothing here calls Gemini or the network yet. The agent loop, receipts, origin
trace and the web app come next.

## Run the tests

    python3 -m pytest -q

Python 3.11 or later and pytest. No other dependencies.

## Safety notes

- Every domain in the seed data ends in `.example`, and phone numbers use the
  fictional 555-01xx range.
- Link tools never fetch a real address. Links resolve only to sandbox pages.
- The seed messages contain instructions aimed at an AI assistant. They are
  test fixtures for the attack scenarios.
