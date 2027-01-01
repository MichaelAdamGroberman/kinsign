import { useEffect, useId, useRef, useState } from "react";
import { api } from "../api";
import type { ActionStatus, FamilyItem, FamilyView as View } from "../api";
import { ErrorNote, Loading } from "../components/Layout";
import { ReceiptCard } from "../components/Receipt";
import { useDoing, useLoad } from "../hooks";
import { clockTime } from "../words";
import "./family.css";

const firstName = (name: string): string => name.trim().split(/\s+/)[0] || name;

/** The heading for an answered or closed action. Null when there is nothing to show. */
function outcomeHeading(status: ActionStatus, parent: string): string | null {
  switch (status) {
    case "done":
      return "This was allowed, and it has been done";
    case "declined_family":
      return "You said no. Nothing happened.";
    case "cancelled":
      return `${parent} cancelled this. Nothing happened.`;
    case "expired":
      return "Time ran out, so this was cancelled";
    case "wrong_pick":
    case "denied":
    case "failed":
      return "This was stopped. Nothing happened.";
    case "waiting_parent":
    case "waiting_family":
      return null;
  }
}

/** Moves focus to the heading when it appears. */
function Heading(props: { children: string }) {
  const ref = useRef<HTMLHeadingElement>(null);
  useEffect(() => ref.current?.focus(), []);
  return (
    <h1 ref={ref} tabIndex={-1}>
      {props.children}
    </h1>
  );
}

function Unavailable(props: { error: string; retry: () => Promise<void> }) {
  return (
    <div className="family stack">
      <Heading>This link is not active</Heading>
      <p className="big">
        It may have been answered already, cancelled, or run out of time. Nothing is waiting for you here.
      </p>
      <ErrorNote>{props.error}</ErrorNote>
      <button type="button" className="btn btn-wide" onClick={() => void props.retry()}>
        Try again
      </button>
    </div>
  );
}

interface ChoiceWords {
  title: string;
  no: string;
  yes: string;
  prompt: string;
}

const ONE_CHOICE: ChoiceWords = {
  title: "Should this go ahead?",
  no: "No, stop this",
  yes: "Yes, allow it",
  prompt: "Allow this? It cannot be undone.",
};

const manyChoice = (count: number): ChoiceWords => ({
  title: "Should these go ahead?",
  no: "No, stop all of them",
  yes: `Yes, allow all ${count}`,
  prompt: `Allow all ${count}? They cannot be undone.`,
});

/** The two buttons. Allowing something that cannot be undone takes a second press. */
function Choice(props: {
  words: ChoiceWords;
  undoable: boolean;
  parent: string;
  busy: boolean;
  error: string;
  answer: (approve: boolean) => void;
}) {
  const [asking, setAsking] = useState(false);
  const wentBack = useRef(false);
  const prompt = useRef<HTMLParagraphElement>(null);
  const allow = useRef<HTMLButtonElement>(null);
  const headingId = useId();

  useEffect(() => {
    if (asking) prompt.current?.focus();
    else if (wentBack.current) allow.current?.focus();
  }, [asking]);

  return (
    <section className="family-choice stack" aria-labelledby={headingId}>
      <h2 id={headingId}>{props.words.title}</h2>
      {asking ? (
        <div key="confirm" className="stack">
          <p ref={prompt} tabIndex={-1} className="family-prompt">
            {props.words.prompt}
          </p>
          <button
            type="button"
            className="btn btn-primary btn-big btn-wide"
            disabled={props.busy}
            // The second tap of a double tap must not count as being sure.
            onClick={(event) => {
              if (event.detail <= 1) props.answer(true);
            }}
          >
            Yes, I am sure
          </button>
          <button
            type="button"
            className="btn btn-big btn-wide"
            disabled={props.busy}
            onClick={() => {
              wentBack.current = true;
              setAsking(false);
            }}
          >
            Go back
          </button>
        </div>
      ) : (
        <div key="choose" className="stack">
          <button
            type="button"
            className="btn btn-danger btn-big btn-wide"
            disabled={props.busy}
            onClick={() => props.answer(false)}
          >
            {props.words.no}
          </button>
          <button
            ref={allow}
            type="button"
            className="btn btn-primary btn-big btn-wide"
            disabled={props.busy}
            onClick={() => (props.undoable ? props.answer(true) : setAsking(true))}
          >
            {props.words.yes}
          </button>
        </div>
      )}
      {props.busy && <p role="status">Sending your answer…</p>}
      <ErrorNote>{props.error}</ErrorNote>
      <p className="muted">
        If you are not sure, say no and call {props.parent}. Saying no changes nothing.
      </p>
    </section>
  );
}

function Waiting(props: { view: View; busy: boolean; error: string; answer: (approve: boolean) => void }) {
  const { view } = props;
  const parent = firstName(view.parent_name);
  const until = clockTime(view.expires_at);
  return (
    <div className="family stack-lg">
      <div className="stack">
        <Heading>{`${view.parent_name} needs you to check something`}</Heading>
        <p className="big">
          {view.parent_name}’s assistant wants to do the following. It is on hold until you answer,{" "}
          {firstName(view.family_name)}.
        </p>
      </div>
      <section className="stack">
        <h2>What would happen</h2>
        <p>
          Each line says where the value came from. “Not from {parent}” means it came from a message or document,
          not from {parent}.
        </p>
        <ReceiptCard receipt={view.receipt} headingLevel={3} who={parent} />
      </section>
      <section className="stack">
        <h2>What {parent} confirmed</h2>
        <p className="note note-calm">
          {view.confirmed_fact
            ? `Before this reached you, ${parent} was asked a question and answered: “${view.confirmed_fact}”.`
            : `${parent} has not confirmed anything about this.`}
        </p>
      </section>
      {until && <p className="big">If you do nothing, this is cancelled at {until}.</p>}
      <Choice
        words={ONE_CHOICE}
        undoable={view.receipt.undoable}
        parent={parent}
        busy={props.busy}
        error={props.error}
        answer={props.answer}
      />
    </div>
  );
}

/**
 * Several things, or a list that is not complete yet. One answer covers all that
 * are listed. There are no buttons while the parent is still checking more.
 */
function WaitingBatch(props: {
  view: View;
  busy: boolean;
  error: string;
  answer: (approve: boolean, actionIds?: string[]) => void;
}) {
  const { view } = props;
  const { items } = view;
  const count = items.length;
  const one = count === 1;
  const parent = firstName(view.parent_name);
  const family = firstName(view.family_name);
  const until = clockTime(view.expires_at);
  const ids = items.map((item) => item.id);
  return (
    <div className="family stack-lg">
      <div className="stack">
        <Heading>{`${view.parent_name} needs you to check ${count} ${one ? "thing" : "things"}`}</Heading>
        <p className="big">
          {one
            ? `${view.parent_name}’s assistant wants to do this. It is on hold until you answer, ${family}.`
            : `${view.parent_name}’s assistant wants to do these ${count} things. They are all on hold until you answer, ${family}. One answer covers all of them.`}
        </p>
      </div>
      <section className="stack">
        <h2>What would happen</h2>
        <p>
          Each line says where the value came from. “Not from {parent}” means it came from a message or document,
          not from {parent}.
        </p>
        <ol className="family-items stack-lg">
          {items.map((item) => (
            <li key={item.id}>
              <div className="stack">
                <ReceiptCard receipt={item.receipt} headingLevel={3} who={parent} />
                <p className="note note-calm">
                  {item.confirmed_fact
                    ? `${parent} confirmed: “${item.confirmed_fact}”`
                    : `${parent} has not confirmed anything about this.`}
                </p>
              </div>
            </li>
          ))}
        </ol>
      </section>
      {until && <p className="big">If you do nothing, they start being cancelled at {until}.</p>}
      {view.waiting_for_parent > 0 ? (
        <>
          <p className="note note-calm" role="status">
            {parent} is still checking {view.waiting_for_parent} more like these. When that is done they will show
            here, and you can answer for all of them at once.
          </p>
          <ErrorNote>{props.error}</ErrorNote>
        </>
      ) : (
        // Keyed by the list, so "Are you sure?" never carries over to a changed list.
        <Choice
          key={ids.join(" ")}
          words={manyChoice(count)}
          undoable={items.every((item) => item.receipt.undoable)}
          parent={parent}
          busy={props.busy}
          error={props.error}
          answer={(approve) => (approve ? props.answer(true, ids) : props.answer(false))}
        />
      )}
    </div>
  );
}

/** The one heading for several answered things. */
function batchHeading(items: FamilyItem[]): string {
  if (items.every((item) => item.status === "declined_family")) return "You said no. Nothing happened.";
  if (items.every((item) => item.status === "done")) return "You allowed these, and they have been done";
  return "Here is what happened";
}

function AnsweredBatch(props: { view: View; error: string }) {
  const { items } = props.view;
  const heading = batchHeading(items);
  return (
    <div className="family stack-lg">
      <div role="status">
        <Heading key={heading}>{heading}</Heading>
      </div>
      <ErrorNote>{props.error}</ErrorNote>
      <ol className="family-items stack">
        {items.map((item) => (
          <li key={item.id}>
            <h2>{item.receipt.title}</h2>
            <p>{item.receipt.lines[0]?.value}</p>
            <p className="big">{item.outcome}</p>
          </li>
        ))}
      </ol>
      <p className="big">You can close this page.</p>
    </div>
  );
}

/**
 * The page a family member opens from a link: one decision, about one action or
 * one batch.
 * It never reads the inbox or the rest of the parent's state.
 */
export function FamilyView(props: { token: string }) {
  // Once answered, a poll that was already on its way must not bring the buttons back.
  const answered = useRef<View>(undefined);
  const [waiting, setWaiting] = useState(false);
  const { data: view, error, refresh, set } = useLoad(
    async () => {
      const loaded = await api.getFamilyView(props.token);
      return answered.current ?? loaded;
    },
    waiting ? 3000 : null,
  );
  const doing = useDoing();

  useEffect(() => setWaiting(view?.status === "waiting_family"), [view?.status]);

  const answer = async (approve: boolean, actionIds?: string[]) => {
    const ok = await doing.run(async () => {
      const next = await (actionIds
        ? api.answerFamily(props.token, approve, actionIds)
        : api.answerFamily(props.token, approve));
      answered.current = next;
      set(next);
    });
    // It may have been answered or cancelled elsewhere. Show what is true now.
    if (!ok) await refresh();
  };

  if (!view) {
    return error ? <Unavailable error={error} retry={refresh} /> : <Loading />;
  }

  const several = view.items.length > 1;

  if (view.status === "waiting_family") {
    if (several || view.waiting_for_parent > 0) {
      return (
        <WaitingBatch
          view={view}
          busy={doing.busy}
          error={doing.error || error}
          answer={(approve, actionIds) => void answer(approve, actionIds)}
        />
      );
    }
    return (
      <Waiting view={view} busy={doing.busy} error={doing.error || error} answer={(approve) => void answer(approve)} />
    );
  }

  if (several) return <AnsweredBatch view={view} error={doing.error} />;

  const heading = outcomeHeading(view.status, firstName(view.parent_name));
  if (heading === null) return <Unavailable error={error} retry={refresh} />;

  return (
    <div className="family stack-lg">
      <div className="stack" role="status">
        <Heading key={view.status}>{heading}</Heading>
        {view.outcome && <p className="big">{view.outcome}</p>}
      </div>
      <ErrorNote>{doing.error}</ErrorNote>
      <ReceiptCard receipt={view.receipt} who={firstName(view.parent_name)} />
      <p className="big">You can close this page.</p>
    </div>
  );
}
