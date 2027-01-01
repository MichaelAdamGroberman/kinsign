# Kinsign screens

TypeScript and React, built with Vite. Five addresses:

| Address | Screen |
| --- | --- |
| `/` | Parent view: tasks, the week, the action feed, and one decision at a time |
| `/family/{token}` | Family view, made for a phone: one receipt, approve or decline |
| `/check` | Check a photo for signs of a scam, from the camera or a file |
| `/contacts` | Made-up emails, texts and voicemails checked against the people on file |
| `/attack` | Write your own scam message |
| `/results` | How it was tested (secondary) |

## Run it

    npm install
    npm run dev:mock     # no server needed; plays the files in samples/
    npm run dev          # talks to the Python server on port 8000
    npm run build        # type check, then build into dist/ for the server
    npm test

`npm run gen` rewrites `src/api/schema.d.ts` from `openapi.json`. The build runs it first.

## Sample mode

`dev:mock` and `build:mock` set `VITE_MOCK=1`. The app then answers from
`samples/` and shows a "Sample mode" bar on every page. The tally is marked as
sample numbers, and the results page shows none, because none were measured.

- `/?sample=state-approve`, `/?sample=state-confirm`, `/?sample=state-finished` open one sample.
- `/family/sample` opens the family sample.
- A family link made in sample mode works in a second tab of the same browser.

## Rules the screens keep

- A photo is made smaller in the browser before it is sent. QR codes are read in the browser and their links are never opened.
- Links found in a photo are shown as plain text.
- Text from messages and receipts is drawn as plain text. It is never HTML and never a link.
- While the parent is answering the one-fact question, the receipt and the action's summary stay hidden, because either would give the answer away.
- The family view never asks for the inbox or a message.
- Names, addresses, message text and Gemini's note on `/contacts` are plain text too. Gemini's note sits in its own block, below what the code found.
- The assistant's closing message is shown as its own claim, below the list of what ran.
- Nothing is inlined, so the build works under a strict Content-Security-Policy. The QR code is drawn as SVG in the browser.

## What the server needs to do

Serve `dist/index.html` for `/`, `/check`, `/contacts`, `/attack`, `/results` and `/family/{token}`, and the files under `dist/assets/` and `dist/samples/` (the example photos, from `public/samples/`).
