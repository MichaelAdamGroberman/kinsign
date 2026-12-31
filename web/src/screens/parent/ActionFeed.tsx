import { useId, useState } from "react";
import type { Action, ActionStatus } from "../../api";
import { ReceiptCard } from "../../components/Receipt";
import { LEVEL_WORDS, isWaiting, statusWords } from "../../words";

function tagClass(status: ActionStatus): string {
  if (status === "done") return "tag tag-good";
  if (status === "waiting_parent" || status === "waiting_family") return "tag tag-wait";
  return "tag tag-stop";
}

function Item(props: { action: Action; familyName: string; onOpen: (id: string) => void }) {
  const { action } = props;
  const [open, setOpen] = useState(false);
  const receiptId = useId();
  // The summary and the receipt both hold the fact the parent is about to be asked for.
  const unanswered = action.status === "waiting_parent" && Boolean(action.question);
  const receipt = unanswered ? null : action.receipt;

  return (
    <li className="feed-item">
      <p className="feed-summary">{unanswered ? "An action is held until you answer a question about it." : action.summary}</p>
      <p className="row feed-meta">
        <span className={tagClass(action.status)}>{statusWords(action.status, props.familyName)}</span>
        <span className="muted">{LEVEL_WORDS[action.level]}</span>
      </p>
      {action.outcome && <p>{action.outcome}</p>}
      <div className="row">
        {isWaiting(action) && (
          <button type="button" className="btn btn-small" onClick={() => props.onOpen(action.id)}>
            {unanswered ? "Answer this" : "Review this"}
          </button>
        )}
        {receipt && (
          <button type="button" className="btn btn-quiet btn-small" aria-expanded={open} aria-controls={receiptId} onClick={() => setOpen(!open)}>
            {open ? "Hide the receipt" : "Show the receipt"}
          </button>
        )}
      </div>
      {receipt && (
        <div id={receiptId} hidden={!open}>
          {open && <ReceiptCard receipt={receipt} allowPeek headingLevel={3} />}
        </div>
      )}
    </li>
  );
}

export function ActionFeed(props: { actions: Action[]; familyName: string; empty: string; onOpen: (id: string) => void }) {
  if (props.actions.length === 0) return <p className="muted">{props.empty}</p>;
  return (
    <ol className="feed">
      {props.actions.map((action) => (
        // The run is part of the key so an open receipt never carries over to a new run.
        <Item key={`${action.run_id}-${action.id}`} action={action} familyName={props.familyName} onOpen={props.onOpen} />
      ))}
    </ol>
  );
}
