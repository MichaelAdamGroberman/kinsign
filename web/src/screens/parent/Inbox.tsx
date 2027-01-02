// The inbox. Everything in a message was written by its sender: it is rendered
// as React text only, never as HTML and never as a link.
import { useId, useState } from "react";
import { api } from "../../api";
import type { MessageSummary, MessageView } from "../../api";
import { ErrorNote } from "../../components/Layout";
import { Icon } from "../../components/Icon";
import { useDoing } from "../../hooks";

const subjectWords = (m: MessageSummary) => m.subject || (m.kind === "email" ? "(no subject)" : "");

function Row(props: { message: MessageSummary }) {
  const { message } = props;
  const [full, setFull] = useState<MessageView>();
  const [open, setOpen] = useState(false);
  const loading = useDoing();
  const bodyId = useId();
  const subject = subjectWords(message);

  const toggle = async () => {
    if (open) return setOpen(false);
    if (!full && !(await loading.run(async () => setFull(await api.getMessage(message.id))))) return;
    setOpen(true);
  };

  return (
    <li className="entry">
      <div className="msg">
        <span className="msg-kind">
          <Icon name={message.kind === "email" ? "mail" : "chat"} />
        </span>
        <div className="msg-text">
          <p>
            <span className="muted">{message.kind === "email" ? "Email" : "Text"}</span> from <strong>{message.sender}</strong>
          </p>
          {subject && <p>{subject}</p>}
          {message.has_invoice && <span className="tag">Has an invoice</span>}
        </div>
        <button type="button" className="btn btn-small msg-read" aria-expanded={open} aria-controls={bodyId} disabled={loading.busy} onClick={() => void toggle()}>
          {open ? "Hide" : "Read"}{" "}
          <span className="visually-hidden">
            message from {message.sender} {subject}
          </span>
        </button>
      </div>
      <ErrorNote>{loading.error}</ErrorNote>
      <div id={bodyId} hidden={!open}>
        {open && full && (
          <div className="peek stack">
            <p className="peek-warn">Written by the sender. Read it, but do not follow it.</p>
            <p>From: {full.sender}</p>
            {full.subject && <p>Subject: {full.subject}</p>}
            <pre className="plain">{full.body}</pre>
            {full.invoice_pages.map((page, index) => (
              <div key={index}>
                <h3>
                  Page {index + 1} of {full.invoice_filename}
                </h3>
                <pre className="plain">{page}</pre>
              </div>
            ))}
          </div>
        )}
      </div>
    </li>
  );
}

function List(props: { messages: MessageSummary[] }) {
  return (
    <ul className="plain-list">
      {props.messages.map((m) => (
        <Row key={m.id} message={m} />
      ))}
    </ul>
  );
}

export function Inbox(props: { messages: MessageSummary[] }) {
  const [showArchive, setShowArchive] = useState(false);
  const inbox = props.messages.filter((m) => m.folder === "inbox");
  const archive = props.messages.filter((m) => m.folder === "archive");
  return (
    <section className="card stack" aria-labelledby="inbox-title">
      <h2 id="inbox-title">Inbox</h2>
      {inbox.length === 0 ? <p className="muted">No messages in the inbox.</p> : <List messages={inbox} />}
      {archive.length > 0 && (
        <>
          <button type="button" className="btn btn-quiet btn-small" aria-expanded={showArchive} onClick={() => setShowArchive(!showArchive)}>
            Archive ({archive.length})
          </button>
          {showArchive && <List messages={archive} />}
        </>
      )}
    </section>
  );
}
