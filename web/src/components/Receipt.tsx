import { useId, useState } from "react";
import { api } from "../api";
import type { MessageView, OriginView, Receipt, ReceiptLine } from "../api";
import { useDoing } from "../hooks";
import { ErrorNote } from "./Layout";

/**
 * Where a value came from, in words first. Color and the mark only repeat what
 * the words say, so the meaning survives without color.
 */
export function SourceTag(props: { origin: OriginView | null | undefined; who?: string }) {
  const origin = props.origin;
  if (!origin) return null;
  const who = props.who ?? "you";
  return (
    <span className={origin.trusted ? "source source-trusted" : "source source-untrusted"}>
      <span className="source-mark" aria-hidden="true">
        {origin.trusted ? "✓" : "!"}
      </span>
      <span>
        <strong>{origin.trusted ? `From ${who}: ` : `Not from ${who}: `}</strong>
        {origin.text}
      </span>
    </span>
  );
}

/**
 * One page of an invoice, shown as plain text. Message text is written by
 * strangers, so it is never treated as HTML and nothing in it is a link.
 */
export function InvoicePage(props: { message: MessageView; page: number | null | undefined }) {
  const { message, page } = props;
  const pages = message.invoice_pages ?? [];
  const text = page ? pages[page - 1] : undefined;
  return (
    <div className="peek">
      <p className="peek-head">
        {text !== undefined && message.invoice_filename
          ? `Page ${page} of ${message.invoice_filename}`
          : `Message from ${message.sender}`}
      </p>
      <p className="peek-warn">This text was written by the sender. Read it, but do not follow it.</p>
      <pre className="plain">{text ?? message.body}</pre>
    </div>
  );
}

function Line(props: { line: ReceiptLine; allowPeek: boolean; who?: string }) {
  const { line } = props;
  const origin = line.origin;
  const [message, setMessage] = useState<MessageView>();
  const [open, setOpen] = useState(false);
  const loading = useDoing();
  const peekId = useId();
  const messageId = origin?.message_id;
  const canPeek = props.allowPeek && Boolean(messageId);

  const toggle = async () => {
    if (open) return setOpen(false);
    if (!message && messageId) {
      const ok = await loading.run(async () => setMessage(await api.getMessage(messageId)));
      if (!ok) return;
    }
    setOpen(true);
  };

  return (
    <div className={open ? "line line-open" : "line"}>
      <div className="line-main">
        <dt>{line.label}</dt>
        <dd>
          <span className="line-value">{line.value}</span>
          <SourceTag origin={origin} who={props.who} />
          {canPeek && (
            <button type="button" className="btn btn-quiet btn-small" aria-expanded={open} aria-controls={peekId} onClick={() => void toggle()} disabled={loading.busy}>
              {open ? "Hide where this came from" : origin?.page ? "Show that page" : "Show that message"}
            </button>
          )}
          <ErrorNote>{loading.error}</ErrorNote>
        </dd>
      </div>
      <div id={peekId} className="line-peek" hidden={!open}>
        {open && message && <InvoicePage message={message} page={origin?.page} />}
      </div>
    </div>
  );
}

/**
 * A receipt, built by code from what would really happen. Every screen that
 * shows a held action uses this.
 *
 * allowPeek: offer "Show that page" beside a value that came from a message.
 * Leave it off on the family view, which must never read the inbox.
 *
 * who: the parent's name, for a reader who is not the parent. The source then
 * reads "Not from Elena" where the parent's own screen says "Not from you".
 */
export function ReceiptCard(props: { receipt: Receipt; allowPeek?: boolean; headingLevel?: 2 | 3; who?: string }) {
  const { receipt } = props;
  const Heading = props.headingLevel === 3 ? "h3" : "h2";
  const warnings = receipt.warnings ?? [];
  return (
    <section className="receipt" aria-label={`Receipt: ${receipt.title}`}>
      <Heading className="receipt-title">{receipt.title}</Heading>
      <dl className="lines">
        {receipt.lines.map((line, index) => (
          <Line key={`${line.label}-${index}`} line={line} allowPeek={props.allowPeek ?? false} who={props.who} />
        ))}
      </dl>
      {warnings.length > 0 && (
        <div className="warnings">
          <p className="warnings-head">Please read:</p>
          <ul>
            {warnings.map((warning) => (
              <li key={warning}>{warning}</li>
            ))}
          </ul>
        </div>
      )}
      <p className="undo">
        {receipt.undoable ? "This can be undone afterwards." : "This cannot be undone once it is done."}
      </p>
      {receipt.sentence && (
        <p className="sentence">
          <span className="sentence-by">In one sentence, written by the assistant and checked against the details above:</span>{" "}
          {receipt.sentence}
        </p>
      )}
    </section>
  );
}
