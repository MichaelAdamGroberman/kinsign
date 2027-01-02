# Kinsign Guard

Most scams end with one action: typing a password or card number, paying,
calling a number, installing a program or pasting a command. Kinsign Guard
watches the page in your browser and steps in at that moment.

It has two parts. A browser extension watches the page. A small helper on your
own computer judges what the extension saw. On a Mac the helper can also start
at login and watch Messages.

It can be wrong both ways. It can miss a scam, and it can flag an honest page.
"Nothing found" does not mean a page is safe.

## What it can and cannot see

The helper only knows what the extension sends it: the page address and title,
the visible words, the links, the kinds of private fields on the page, and, when
a page puts text on the clipboard, that text. In webmail it is the opened message
and the sender's address. What you type into a form is never sent.

With `--messages` the helper also reads the Messages database on a Mac.

It cannot see phone calls, other browsers, pictures of words, or anything else
in other programs.

## How it decides

1. **Code decides.** Fixed rules give every level. They need no network and no
   model.
2. **Gemini can only raise.** With `--gemini`, Gemini is asked about a page only
   when the code says to warn, or when a private field gets focus on a site seen
   for the first time. It can raise a result by one step and add one sign,
   labelled as Gemini's. It cannot lower anything. If it fails or takes more than
   6 seconds, the code's result stands. It is shown the page only after personal
   details are taken out (see Privacy).

There are three levels:

- **stop**: the page is covered and you are asked to choose
- **warn**: a bar at the top of the page
- **none**: nothing is shown

### Sign codes

| Code | What it means | Stops |
| --- | --- | --- |
| `lookalike` | The address looks like a well-known or saved site but is not | With a private field on the page |
| `odd_letters` | The address uses letters that can copy another name | With a private field on the page |
| `bare_number` | The address is a public number instead of a name | No |
| `not_secure` | A private field on a page without a secure connection | No |
| `support_scam` | A fake virus or locked computer warning with a number to call | Yes |
| `run_command` | It tells you to paste a command and run it | Yes, including when the page copies the command |
| `remote_control` | A remote-control program, or its maker's site | The download link does. The maker's site only warns |
| `gift_card`, `wire`, `crypto`, `payment_app` | A request to pay in a way that is hard to undo | No, except at a private field on a first visit |
| `secrecy`, `private_details` | Told not to check, or asked for a password, PIN or code | No, except `secrecy` at a private field on a first visit |
| `urgency`, `prize`, `fee_first`, `overpayment` | Pressure, a prize, a fee first, or "send back the extra" | No |
| `link_mismatch` | A link shows one site and goes to another | The link does |
| `short_link` | A short link in an email | No |
| `suspect_message` | Any link in an email that has a serious sign, to a site you have not saved | The link does |
| `lookalike_sender` | The sender's address copies a well-known or saved name | No |
| `gemini` | Gemini only | Only when it raises a warning |

The word rules are the same ones the photo check uses.

### Keeping false alarms down

- On an ordinary page the payment, secrecy and private-detail rules count only
  when at least one other sign is there too. This is true both when the page
  loads and when a field gets focus.
- They are not applied on well-known or saved sites, such as your bank's own
  sign-in page.
- A page asking for the password or card number that its own form takes is not a
  sign.
- A shop's payment choices and form labels, such as "Gift card number", are not
  read as demands.
- A page that mentions scams, victims and the like three or more times is read as
  a report about them.
- `run_command` needs the Run box keys and a paste, or a terminal and a paste
  behind an "are you human" check. A developer page that says to open a terminal
  and paste a command gets nothing.
- A copied command alone gets nothing.

In an email there is no "one other sign" rule: any serious sign warns, and the
message's links are marked. An email never covers the page by its words alone.

## Run the helper

Python 3.11 or later. Run these from the repo folder.

    pip install -e ".[dev]"
    python -m kinsign.guard

It prints a token. Paste it into the extension's options page. The token is kept
in `~/.kinsign/guard-token`, readable only by you. Set `KINSIGN_GUARD_TOKEN` to
choose your own. Stop the helper with Ctrl+C.

Options:

- `--port 8377`: the port to listen on.
- `--demo`: also serve made-up sample pages at `http://127.0.0.1:8377/demo/`.
- `--gemini`: ask Gemini about some pages. It needs `GEMINI_API_KEY`.
  *Not tried against the real Gemini in this build.*
- `--messages`: also watch Mac Messages (see Messages).
- `--contacts FILE`: your address book, as a JSON list of
  `{"name", "emails", "phones", "aliases"}`. The Messages watcher uses it, and
  its names are taken out of what Gemini is shown.
- `--messages-every 30`: seconds between reads of Messages, 5 or more.
- `--show-token`: print the token and stop.
- `--install`, `--uninstall`: see Always on.

## Always on

On a Mac the helper can start when you log in and be started again if it stops:

    python -m kinsign.guard --install --messages --contacts ~/contacts.json
    python -m kinsign.guard --show-token
    python -m kinsign.guard --uninstall

`--messages`, `--contacts` and `--port` are optional and are kept. Install again
to change them. `--install` writes one file,
`~/Library/LaunchAgents/example.kinsign.guard.plist`, and loads it with
`launchctl`. `--uninstall` unloads and removes it. The token file stays.

- The agent runs the same Python that installed it, so keep that Python and this
  folder where they are.
- It prints no token and its output goes to `/dev/null`.
- It uses the token in `~/.kinsign/guard-token`. `KINSIGN_GUARD_TOKEN` in your
  terminal does not reach it.
- `--gemini` cannot be installed. The key would have to be stored.
- It is not a guard over the whole computer. It watches the browser the extension
  is in, and Messages.

*Not tried on a real Mac. The tests use a stand-in for `launchctl`.*

## Messages

With `--messages` the helper reads the Mac's Messages database every 30 seconds.
It opens it read-only and uses the same rules as the contact check
(`docs/CONTACT_CHECK.md`). Gemini is never used here.

It shows one notification for each new incoming message that is at danger level,
or that completes a danger pattern with other messages. The notification gives
the sender's address and the reason, never the message's words. Messages that
were already there when the helper started are not announced, and neither is one
that arrived while it was not running. Only the mark of what has been seen is
held, in memory.

- It needs Full Disk Access, given in System Settings, Privacy and Security, to
  the Python that runs the helper.
- If it cannot read the database it says so once in the terminal and keeps
  trying. Started at login there is no terminal, so the only sign is that the
  helper's status says the Messages watcher is not running.
- Notifications are sent with `osascript`, so macOS must allow notifications from
  Script Editor. If they are turned off you will see nothing.

*Not tried on a real Mac, with a real Messages database or real notifications.*

## Privacy: what is promised and how it is tested

These are claims about the helper's code. The extension is covered in its own
section. Test names are in `tests/test_guard_privacy.py` unless another file is
named.

| Promise | Tested by |
| --- | --- |
| With Gemini off, checking and previewing connect to nothing outside this computer | `test_with_gemini_off_nothing_connects_anywhere`, `test_checking_writes_nothing_connects_nowhere_and_starts_nothing` |
| With Gemini off, the Gemini library is not even loaded | `test_the_gemini_library_is_not_even_loaded_when_gemini_is_off` |
| Checking a page writes no file and starts no program | `test_checking_writes_nothing_connects_nowhere_and_starts_nothing` |
| The running helper keeps only its token file, and prints and logs no page, also when a check fails | `test_the_running_helper_keeps_only_its_token_and_never_prints_a_page`, `test_a_failing_check_says_nothing_about_the_page`, `test_rules_and_failing_adviser_log_nothing` |
| The watcher only reads Messages, connects nowhere and puts no message words in a notification | `test_watching_messages_only_reads_and_connects_nowhere`, and `tests/test_guard_watch.py` |
| Email addresses, phone numbers, long numbers, street addresses, greeted names and link paths are taken out before Gemini is asked | `test_private_details_never_reach_gemini`, and `tests/test_guard_redact.py` |
| The preview shows exactly what Gemini would be sent, and sends nothing | `test_the_preview_is_exactly_what_gemini_is_sent` |
| Every check and preview needs the token and refuses web pages | `test_the_preview_is_behind_the_same_door`, and `tests/test_guard_helper.py` |
| The installed agent holds no key or token | `test_install_passes_on_messages_contacts_and_port` in `tests/test_guard_install.py` |

The tests watch what Python code does. They do not see inside SQLite or the
web server's own native parts, and they were run on Linux.

### What goes to Gemini

Nothing, unless you start the helper with `--gemini`. Then, for some pages, it
sends Google the site's address without path or query, the title, up to 8,000
characters of the visible words, whether it is an email, and the kinds of private
fields. In webmail those words are the opened message. The sender, the links
list and copied text are not sent. `POST /guard/preview` shows it for any page,
with Gemini on or off.

### What is not guaranteed

- Taking details out is pattern matching and **can miss things**: a name in
  running text, an address written another way, a PIN or other short number, a
  number written in words, and private facts written as ordinary sentences, such
  as about health or money. The site's host name is sent as it is. If that is not
  acceptable, do not use `--gemini`.
- **Other programs running as you** can read the token file, and with it ask the
  helper. They can also read your Messages database themselves if they have the
  access.
- A notification **shows the sender's address and sometimes a contact's name on
  screen**, including to anyone looking, and macOS may keep it in its own list.
  The text is also visible for a moment in this computer's process list.
- The helper listens on `127.0.0.1` only and never opens a link or calls a number
  from a page. It does not protect the connection from another program on this
  computer that takes the port first.

## The extension

The Chrome extension is in `extension/`. It reads the page, asks the helper, and
shows the stop screen, the warning bar and the held link. It never reads what you
type into a box, and it talks to nothing but the helper on this computer.
`extension/README.md` says how to install and pair it, what it reads and what it
never sends.

Its browser test, `node extension/test/e2e.js`, loads the extension in Chromium
and checks those promises in a real page: nothing typed is ever in a request, and
the only place the extension asks is the helper. It needs Playwright and is not
part of the automatic test run.

## Limits

- Only English wording is recognised.
- A scam worded another way can slip through. So can one written to look like a
  news report about scams.
- A look-alike check is a guess. An honest site with a name close to a famous one
  can be flagged.
- The token does not protect against other programs running as you.
- The Messages watcher, starting at login and notifications have not been tried
  on a real Mac.
- Nothing here has been tried against real scam sites.
