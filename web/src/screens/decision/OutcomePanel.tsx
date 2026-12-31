// What happened, in plain words. Nobody is blamed here.
import type { Ref } from "react";
import type { Action, ActionStatus } from "../../api";
import { ReceiptCard } from "../../components/Receipt";
import { Heading } from "./parts";

type Settled = Exclude<ActionStatus, "waiting_parent" | "waiting_family">;

interface Words {
  title: (familyName: string) => string;
  /** Shown when the server sent no outcome line. */
  fallback: string;
  note: string;
}

const WORDS: Record<Settled, Words> = {
  done: { title: () => "Done", fallback: "This was done.", note: "note note-good" },
  wrong_pick: {
    title: () => "This was cancelled. Nothing happened.",
    fallback: "Nothing was saved or paid.",
    note: "note note-calm",
  },
  cancelled: { title: () => "Cancelled. Nothing happened.", fallback: "Nothing was saved or paid.", note: "note note-calm" },
  declined_family: {
    title: (name) => `${name} said no. Nothing happened.`,
    fallback: "Nothing was saved or paid.",
    note: "note note-calm",
  },
  expired: { title: () => "Time ran out, so this was cancelled", fallback: "Nothing was saved or paid.", note: "note note-calm" },
  denied: { title: () => "This was blocked", fallback: "This is never allowed.", note: "note note-calm" },
  failed: { title: () => "This did not work", fallback: "Something stopped it from finishing.", note: "note note-calm" },
};

export function OutcomePanel(props: {
  action: Action;
  headingRef: Ref<HTMLHeadingElement>;
  familyName: string;
  onDone: () => void;
}) {
  const { action } = props;
  // The screen only draws this panel for a settled action.
  const status = action.status as Settled;
  const words = WORDS[status];

  return (
    <>
      <Heading headingRef={props.headingRef}>{words.title(props.familyName)}</Heading>
      <div role="status" className="stack">
        <p className={`${words.note} decision-text`}>{action.outcome || words.fallback}</p>
        {status === "wrong_pick" && (
          <p>
            Your answer and what the assistant was about to do were different, so the check stopped it. That is the check
            doing its job.
          </p>
        )}
      </div>
      {action.receipt && <ReceiptCard receipt={action.receipt} allowPeek />}
      <div className="decision-actions">
        <button type="button" className="btn btn-primary btn-big" onClick={props.onDone}>
          Back to home
        </button>
      </div>
    </>
  );
}
