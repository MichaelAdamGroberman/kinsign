import { useState } from "react";
import { api } from "../api";
import type { ContactCheck, ContactCheckItem, ContactPatternView, ContactProfileView } from "../api";
import { ErrorNote, Loading } from "../components/Layout";
import { useLoad } from "../hooks";
import { CHANNEL_WORDS, dayWords, SEVERITY_WORDS, timeWords } from "../words";
import "./contacts.css";

// Names, addresses, message text and Gemini's note come from strangers or a model.
// They are only ever drawn as plain text: never as HTML and never as a link.

const POLL_MS = 3000;
const RANK = { danger: 3, warning: 2, note: 1 } as const;
const TAG = { danger: "tag tag-stop", warning: "tag tag-wait", note: "tag" } as const;

type Severity = keyof typeof RANK;

export function ContactCheckPage() {
  const [pending, setPending] = useState(false);
  const { data, error } = useLoad(
    async () => {
      const value = await api.getContactCheck();
      setPending(value.advice_status === "pending");
      return value;
    },
    pending ? POLL_MS : null,
  );

  return (
    <div className="stack-lg">
      <div className="page-head">
        <h1>Check who it’s from</h1>
        <p className="lead">
          Scams often pretend to be someone you already know, by email, text or voicemail. This page compares each
          message with the addresses and numbers on file and says what does not add up.
        </p>
        <p className="note note-calm" role="note">
          This page uses made-up messages. To check your own mail and texts, run the command on your own computer.
          Nothing is uploaded.
        </p>
      </div>

      <ErrorNote>{error}</ErrorNote>
      {data ? <Checked check={data} /> : !error && <Loading />}
    </div>
  );
}

function Checked({ check }: { check: ContactCheck }) {
  const gemini = check.advice_status !== "unavailable";
  // The server sends newest first, and the sort keeps that order within one severity.
  const flagged = check.items
    .filter((item) => item.severity !== null)
    .sort((a, b) => RANK[b.severity as Severity] - RANK[a.severity as Severity]);
  const normal = check.items.filter((item) => item.severity === null);
  const often = check.contacts.filter((contact) => contact.common);
  const others = check.contacts.filter((contact) => !contact.common);
  const byId = new Map(check.items.map((item) => [item.id, item]));

  return (
    <div className="contacts-split">
      <section className="stack contacts-side" aria-labelledby="often-title">
        <h2 id="often-title">People {check.owner_name.split(" ")[0]} talks to often</h2>
        {often.length > 0 ? <Contacts contacts={often} /> : <p>No one yet.</p>}
        {others.length > 0 && (
          <>
            <h3>Also on file</h3>
            <Contacts contacts={others} />
          </>
        )}
      </section>

      <div className="stack-lg contacts-main">
      <section className="stack" aria-labelledby="patterns-title">
        <h2 id="patterns-title">Patterns across messages</h2>
        {check.patterns.length > 0 ? (
          <ul className="plain-list contacts-list">
            {check.patterns.map((pattern, index) => (
              <Pattern key={index} pattern={pattern} byId={byId} />
            ))}
          </ul>
        ) : (
          <p>No patterns were found.</p>
        )}
      </section>

      <section className="stack" aria-labelledby="flagged-title">
        <h2 id="flagged-title">Needs a second look</h2>
        {check.advice_status === "pending" && (
          <p className="muted" role="status">
            Gemini is still reading these. Its notes will appear here. The checks below are already complete.
          </p>
        )}
        {flagged.length > 0 ? (
          <ul className="plain-list contacts-list">
            {flagged.map((item) => (
              <Flagged key={item.id} item={item} gemini={gemini} />
            ))}
          </ul>
        ) : (
          <p>Nothing was flagged.</p>
        )}
      </section>

      <section className="stack" aria-labelledby="normal-title">
        <h2 id="normal-title">Looks normal</h2>
        <p>Nothing was found in these. That does not prove they are safe.</p>
        {normal.length > 0 && (
          <ul className="contacts-normal">
            {normal.map((item) => (
              <li key={item.id}>
                <Summary item={item} />
                {gemini && item.advice && <GeminiNote lines={[item.advice]} />}
              </li>
            ))}
          </ul>
        )}
      </section>
      </div>
    </div>
  );
}

function Contacts({ contacts }: { contacts: ContactProfileView[] }) {
  return (
    <ul className="plain-list contacts-people">
      {contacts.map((contact) => (
        <li className="card" key={contact.name}>
          <p className="contacts-name">{contact.name}</p>
          {[...contact.emails, ...contact.phones].map((address) => (
            <p key={address}>{address}</p>
          ))}
          <p className="muted">
            {contact.messages} {contact.messages === 1 ? "message" : "messages"}
          </p>
        </li>
      ))}
    </ul>
  );
}

function whenWords(when: string): string {
  if (!when) return "Time not known";
  const time = timeWords(when);
  return time ? `${dayWords(when)} at ${time}` : dayWords(when);
}

/** "Text message from +1 201 555 0193, Wednesday, December 30 at 4:42 PM" */
function Summary({ item }: { item: ContactCheckItem }) {
  const who =
    item.display_name && item.address
      ? `${item.display_name} (${item.address})`
      : item.display_name || item.address || "an unknown sender";
  return (
    <span className="contacts-text">
      {CHANNEL_WORDS[item.channel]} from {who}, {whenWords(item.when)}
    </span>
  );
}

function Pattern({ pattern, byId }: { pattern: ContactPatternView; byId: Map<string, ContactCheckItem> }) {
  const items = pattern.item_ids.flatMap((id) => byId.get(id) ?? []);
  return (
    <li className={`card stack contacts-card contacts-${pattern.severity}`}>
      <p>
        <span className={TAG[pattern.severity]}>{SEVERITY_WORDS[pattern.severity]}</span>
      </p>
      <h3 className="contacts-text">{pattern.reason}</h3>
      {items.length > 0 && (
        <div>
          <p className="label">Messages in this pattern</p>
          <ul>
            {items.map((item) => (
              <li key={item.id}>
                <Summary item={item} />
              </li>
            ))}
          </ul>
        </div>
      )}
    </li>
  );
}

/** Who the message says it is from: the name shown, or a name it claims in its words. */
function claimedName(item: ContactCheckItem): string {
  const claimed = item.flags.find((flag) => flag.code === "name_not_on_file")?.contact;
  return item.display_name || claimed || item.contact || "No name given";
}

function Flagged({ item, gemini }: { item: ContactCheckItem; gemini: boolean }) {
  const severity = item.severity as Severity;
  const found = item.flags.filter((flag) => flag.source === "code");
  const notes = [item.advice, ...item.flags.filter((flag) => flag.source === "gemini").map((flag) => flag.reason)];
  const lines = notes.filter((line) => line !== "");
  return (
    <li className={`card stack contacts-card contacts-${severity}`}>
      <p className="row">
        <span className={TAG[severity]}>{SEVERITY_WORDS[severity]}</span>
        <span className="tag">{CHANNEL_WORDS[item.channel]}</span>
      </p>
      <dl className="contacts-facts">
        <dt>Says it is from</dt>
        <dd>{claimedName(item)}</dd>
        <dt>{item.channel === "email" ? "Email address" : "Number"}</dt>
        <dd>{item.address || "Not shown"}</dd>
        {item.reply_to && (
          <>
            <dt>Replies go to</dt>
            <dd>{item.reply_to}</dd>
          </>
        )}
        <dt>When</dt>
        <dd>{whenWords(item.when)}</dd>
      </dl>
      {found.length > 0 && (
        <ul className="contacts-reasons">
          {found.map((flag, index) => (
            <li key={index}>{flag.reason}</li>
          ))}
        </ul>
      )}
      {gemini && lines.length > 0 && <GeminiNote lines={lines} />}
      <div className="peek">
        <p className="peek-head">{item.channel === "voice" ? "What the voicemail says" : "What the message says"}</p>
        {item.subject && <p className="plain contacts-subject">{item.subject}</p>}
        <p className="plain">{item.body}</p>
      </div>
    </li>
  );
}

function GeminiNote({ lines }: { lines: string[] }) {
  return (
    <div className="claim">
      <span className="claim-by">Gemini’s note</span>
      {lines.map((line, index) => (
        <p className="claim-text contacts-text" key={index}>
          {line}
        </p>
      ))}
    </div>
  );
}
