# Contact check

Many scams work by pretending to be someone you already know. The contact check
reads your email, texts and voicemails and points out what does not add up. It
compares each new message with your address book and with how that person
usually gets in touch.

It can be wrong both ways. It can miss a scam, and it can flag an honest
message. "Nothing found" does not mean a message is safe. When money or a code
is at stake, call the person on a number you already have.

## How it decides

1. **Code decides.** Fixed rules raise every flag and pattern below. They need no
   network and no model.
2. **Gemini only adds a note.** With `--gemini`, Gemini reads some of the flagged
   messages. It can add one flag and a short summary, labelled as Gemini's. It
   cannot remove or lower a flag the code raised. If it fails or times out, the
   code's result stands.

There is one exception to keep in mind. For a voicemail, Gemini writes down what
was said, and the rules then read that transcript. A mistake in the transcript
can change the result.

## What is checked

Each flag has a level:

- **danger**: a strong sign that someone is pretending to be a contact
- **warning**: check with the person another way before acting
- **note**: unusual, worth knowing

### Flags on one message

| Flag code | Level | What it means |
| --- | --- | --- |
| `name_not_on_file` | danger | It says it is from someone you know, but the address or number is not the one on file |
| `lookalike_address` | danger | The email address looks almost like one on file, but is not the same |
| `reply_to_differs` | warning, or danger if the sender is on file or claims to be a contact | A reply would go to a different address from the one that sent it |
| `auth_failed` | danger | The email failed the mail server's sender checks (SPF, DKIM or DMARC) for an address or domain you know |
| `new_number_claim` | danger | A text or voicemail from a number not in your address book talks about a new or lost phone |
| `unusual_channel` | note | This person does not usually reach you this way (needs 5 or more earlier messages) |
| `unusual_hour` | note | This person does not usually write at this time of day (needs 8 or more earlier messages from them) |
| `asks_for_money` | warning | It asks for money or gift cards |
| `asks_for_codes` | warning | It asks about a code, PIN or password |
| `asks_for_secrecy` | warning | It says not to check with anyone, or that it is already approved |
| `urgency` | note | It pushes you to act quickly |
| `own_callback_number` | warning | It gives its own phone number to call. The reason shows the number you have on file, if there is one |
| `does_not_sound_like_them` | warning | Gemini only: it does not sound like the way this person usually gets in touch |

One ordinary request from an address in your address book is not flagged. "Can
you send me $20 for the cake?" from Dana's real number passes. Two different
signs in one message, or another problem with the sender, and they are all
listed. A message shows at most 8 flags.

### Patterns across messages

Some scams only show when you put several messages side by side. Patterns look
back 14 days.

| Pattern code | Level | What it means |
| --- | --- | --- |
| `setup_then_ask` | danger | A sender not in your address book first claimed to be someone you know, or to have a new number, and within 7 days asked for money or a code |
| `one_sender_many_names` | danger | One sender not in your address book has claimed to be two or more different people you know |
| `shared_callback` | danger | Different senders, none in your address book, lead to the same phone number or web site that is not on file, and at least one of the messages is flagged |
| `imitated_on_many_channels` | danger | The same contact was imitated in more than one way, such as by email and by phone |
| `repeated_pressure` | warning | One sender not in your address book pressed or asked three or more times within 48 hours |
| `known_sender_changed` | warning | An address on file sent two or more flagged requests for money, codes or secrecy. The account or phone may be in someone else's hands |

## Who counts as someone you know

- Everyone in the contacts file you give with `--contacts`.
- Anyone you have written to, as found in your sent messages.

Mail that only arrives never makes an address known, so a fake cannot vouch for
itself.

For each person the check notes which channels and hours they use. The web page
also lists who you talk to often: 5 or more messages, at least one of them sent
by you.

## Try it with made-up messages

Python 3.11 or later. Run these from the repo folder.

    pip install -e ".[dev]"
    python -m kinsign.contact_check --demo

It checks 12 new messages and ends with:

    Checked 12 new messages: 7 flagged (4 danger, 2 warning, 1 note), 3 patterns

Add `--all` to list the messages nothing was found in, and `--show-text` to print
what each listed message says.

## Check your own messages

The command runs on your own computer and only reads. Give one source or several
in the same command. `python -m kinsign.contact_check --help` lists every option.

### Your contacts file

Give this with every source. Without it, only people you have written to are
known. It is a JSON list. Each entry needs a `name`. `emails`, `phones` and
`aliases` are optional lists. Aliases shorter than 3 letters are ignored.

    [
      {
        "name": "Dana Park",
        "emails": ["dana.park@mailbox.example"],
        "phones": ["+1 201 555 0119"],
        "aliases": ["Dana"]
      },
      {
        "name": "First Harbor Bank",
        "emails": ["alerts@firstharborbank.example"],
        "phones": ["+1 201 555 0192"]
      }
    ]

Save it as `contacts.json`. Use the real addresses and numbers you trust, for
example the number printed on your bank card.

### Email over IMAP (Gmail and others)

*Not tried in this build. The reader has only been tested against a stand-in
mail server.*

There is no "sign in with Google" button. Mail is read over IMAP with an app
password. For Gmail, Google only offers app passwords once 2-Step Verification is
on. Make one in your Google account, then type it in without it showing on
screen:

    read -rs KINSIGN_IMAP_PASSWORD; export KINSIGN_IMAP_PASSWORD
    python -m kinsign.contact_check --imap-host imap.gmail.com --imap-user you@mailbox.example --contacts contacts.json

The password is read only from `KINSIGN_IMAP_PASSWORD`. It is never an option on
the command line. Run `unset KINSIGN_IMAP_PASSWORD` when you are done.

It reads the inbox and the sent folder (`[Gmail]/Sent Mail`, `Sent` or
`Sent Messages`), up to 200 messages from each, going back 90 days. Folders are
opened read-only, and nothing is marked as read. Attachments are never opened.

### iMessage and texts on a Mac

*Not tried in this build. The reader has only been tested against a small
made-up database, never on a real Mac.*

The Mac keeps messages in `~/Library/Messages/chat.db`. To let the command read
it, open System Settings, then Privacy & Security, then Full Disk Access, and
turn it on for your terminal app. Then:

    python -m kinsign.contact_check --imessage --contacts contacts.json

To read a copy somewhere else, put its path after `--imessage`. The newest 50,000
messages are read. Messages carry no contact names, only numbers and addresses.

### Texts from an Android phone

An app cannot read Google Messages directly. Install "SMS Backup & Restore" on
the phone, back up your messages to an XML file, and copy that file to your
computer. Then:

    python -m kinsign.contact_check --android-sms sms-backup.xml --contacts contacts.json

*This command has been run on a made-up export file. It has not been tried on an
export from a real phone.*

The export holds your private messages. Delete it when you are done.

### A voicemail recording

*Not tried in this build with this command.*

Save the voicemail as a file: `wav`, `mp3`, `mpeg`, `m4a`, `aac`, `ogg`, `flac`
or `webm`, up to 10 MB. This sends the recording to the Gemini API, so you need a
key in `GEMINI_API_KEY`. Give the number that called with `--caller`:

    export GEMINI_API_KEY=your-key
    python -m kinsign.contact_check --voicemail voicemail.m4a --caller "+1 201 555 0194" --contacts contacts.json

Gemini writes down what was said and who the caller says they are. The rules then
check that against the number. It does not tell whether the voice is real.

### Gemini's note

*Not tried in this build with this command.*

Add `--gemini` to any command above. It needs `GEMINI_API_KEY`.

    python -m kinsign.contact_check --android-sms sms-backup.xml --contacts contacts.json --gemini

It covers up to 10 flagged messages, most serious first. `--gemini-max` changes
that number.

### Other options

- `--days 14`: incoming messages from the last 14 days are checked. Older ones
  are used to learn what is usual. Change the number to look further.
- Exit status: 0 means nothing was flagged, 1 means something was flagged, and
  2 means it could not run, or a source could not be read and the others had
  nothing flagged.

## Privacy

- The command runs on your own computer.
- It only reads. It never sends, deletes or marks a message.
- It does not open links or call numbers found in messages.
- Nothing is uploaded to the Kinsign site. For email, it connects to your own
  mail server to read it.
- Two options send data to Google's Gemini API:
  - `--gemini` sends the subject and text of each flagged message it covers,
    along with up to five earlier messages from the contact concerned.
  - `--voicemail` sends the whole recording.
- Without those two options, nothing goes to Gemini.

## On the web page

The site has a page at `/contacts`, "Check who it's from". It shows the same
checks on made-up messages only. It cannot read your mail or texts. The data
behind it comes from `GET /api/contact-check`.

If the server has a `GEMINI_API_KEY`, it also asks Gemini about the made-up
messages. This is true of the local dev server too.

## Limits

**What it does not do**

- It has no access to live phone calls. It only reads a recording you give it.
- It cannot detect a cloned or computer-made voice. A voice that sounds like
  someone is not proof it is them.
- It does not read picture messages (MMS).
- It does not handle group chats as groups. Android group messages are not read.
  On a Mac, a message from a group chat may be read as if it was sent to you
  alone, and some of your own group messages are skipped.
- There is no Gmail sign-in. Use IMAP with an app password.
- Only English wording is recognised.

**Not tried on real data**

- The IMAP, Mac Messages and Android readers have only been tried against
  made-up data. They have not been tried on a real mailbox, Mac or phone.
- Newer Mac messages store their text in a packed form. Reading it is a
  best effort, and a message that cannot be read is skipped.

**Where it can be fooled**

- Caller ID can be faked. An email address or phone number on file can be faked
  or taken over. A scam from the real number may get no flag at all.
- If you once replied to a scammer, that address counts as one you know. It is
  still checked for imitating your address book, but some warnings no longer
  apply to it.
- The rules match certain words and shapes. A scam worded another way can slip
  through.
- A scammer who changes number and wording each time is not linked into a
  pattern.

**False alarms**

- Honest messages can be flagged: a friend with a real new number, two people
  with near-identical addresses, or a message at an odd hour.
- An Android export shows the name saved on the phone. Put that person's number
  in your contacts file, or a real message may be flagged as not on file.

**Reading limits**

- Only the first 200,000 bytes of an email and 20,000 characters of its text are
  read. Only the top sender-check header is trusted.
- A mail folder with another name, such as a sent folder in another language, is
  not read.
- One badly formed entry makes a whole Android export unreadable. Exports over
  100 MB are refused.
