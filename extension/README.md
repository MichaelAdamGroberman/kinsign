# Kinsign Guard: the browser extension

Watches the page you are on and steps in at the moment of action: a full stop screen, a warning
bar, a held link, or a halted password box. The scam rules run in the Kinsign helper on your own
computer. This extension only reads the page and asks the helper.

It warns about common signs. It cannot spot every scam, and no warning does not mean a page can
be trusted.

## Install

1. Open `chrome://extensions` in Chrome.
2. Turn on **Developer mode** (top right).
3. Press **Load unpacked** and choose this `extension/` folder.

## Pair it with the helper

1. Start the helper: `python -m kinsign.guard`. It prints a pairing code.
2. The settings page opens when you first install. You can also open it from the toolbar icon,
   then **Settings**.
3. Paste the code, leave the port as 8377 unless you changed it, and press **Save**.

You can also list your own sites there (your bank, for example), so that copies of them stand out.

A badge reading **off** on the toolbar icon means the guard cannot reach the helper or the code
is wrong. Nothing is being checked then.

## What it reads

- The page address, without anything after `?` or `#`, and the page title.
- The words you can see on the page, up to 20,000 characters. In webmail, the opened message and
  its sender.
- Where links go and what they say, up to 200.
- Which kinds of sensitive boxes are on the page (password, card, code, identity number, bank).
  Only the kind, never what is in them.
- Text a page puts on your clipboard by itself, only when it looks like a computer command.

## What it never sends

- Anything typed into a box, a text area or an editable area. Those parts of the page are skipped.
- Anything to any place except the helper at `127.0.0.1`. There are no analytics and no remote code.

It keeps in the browser: your settings, the names of sites it has seen (to know when one is new to
you), and, until the browser closes, your "keep going" choices and the last result for each tab.

## See what would be sent

The pop-up has a button, **See what Gemini would be sent for this page**. It asks the helper what
it would hand to Gemini for the page in front of you, after removing private details, and shows
it. Nothing is sent to Google by pressing it. The pop-up also says whether the helper is watching
Messages.

## Limits

- Only the main page is read, not frames inside it.
- Opening a link from the right-click menu is not held.
- The first check happens just after the page loads, so a very quick click can get in first.
- It does not run in private windows unless you allow it in `chrome://extensions`.

## Test

    node extension/test/e2e.js

To run it against a real helper, set `GUARD_HELPER_URL`, `GUARD_TOKEN` and `GUARD_PAGES_URL`
(the helper's `/demo/` address), and optionally `GUARD_LOOKALIKE_URL`. Screenshots are written to
`/tmp/guard-shots/`.
