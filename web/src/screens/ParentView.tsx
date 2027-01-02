// The parent's home screen. When an action needs an answer, the decision screen
// takes the whole page ("one decision per screen"); otherwise this is a
// dashboard of what can be asked, what ran, and what is coming up.
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api";
import { ErrorNote, Loading } from "../components/Layout";
import { useLoad } from "../hooks";
import { isWaiting } from "../words";
import { DecisionScreen } from "./decision/DecisionScreen";
import { Inbox } from "./parent/Inbox";
import { RunCard } from "./parent/RunCard";
import { StartOver } from "./parent/StartOver";
import { TaskCard } from "./parent/TaskCard";
import { Week } from "./parent/Week";
import "./parent/parent.css";

const POLL_MS = 1500;

export function ParentView() {
  const [poll, setPoll] = useState(false);
  const { data: state, error, refresh, set } = useLoad(() => api.getState(), poll ? POLL_MS : null);
  const [focusId, setFocusId] = useState<string | null>(null);
  const [dismissed, setDismissed] = useState<ReadonlySet<string>>(() => new Set<string>());
  const heading = useRef<HTMLHeadingElement>(null);
  const cameBack = useRef(false);

  const runActive = state?.run?.status === "working" || state?.run?.status === "waiting";
  const shouldPoll = runActive || (state?.actions.some(isWaiting) ?? false);
  useEffect(() => setPoll(shouldPoll), [shouldPoll]);

  const focused = state?.actions.find((a) => a.id === focusId);
  const next = focused ?? state?.actions.find((a) => a.status === "waiting_parent" && !dismissed.has(a.id));
  // Hold on to the action once shown, so its outcome stays up until "Back".
  if (next && next.id !== focusId) setFocusId(next.id);

  useEffect(() => {
    if (next || !cameBack.current) return;
    cameBack.current = false;
    heading.current?.focus();
  }, [next]);

  const forget = useCallback(() => {
    setFocusId(null);
    setDismissed(new Set<string>());
  }, []);

  if (!state) {
    if (!error) return <Loading />;
    return (
      <div className="stack">
        <ErrorNote>{error}</ErrorNote>
        <button type="button" className="btn" onClick={() => void refresh()}>
          Try again
        </button>
      </div>
    );
  }

  if (next) {
    return (
      <DecisionScreen
        key={next.id}
        action={next}
        state={state}
        onChanged={() => void refresh()}
        onDone={() => {
          cameBack.current = true;
          setDismissed((old) => new Set(old).add(next.id));
          setFocusId(null);
        }}
      />
    );
  }

  const firstName = state.parent_name.split(" ")[0];

  return (
    <div className="parent stack-lg">
      <header className="page-head">
        <h1 ref={heading} tabIndex={-1}>
          Hello, {firstName}
        </h1>
        <p className="lead">Ask for help below. Anything that matters waits for your yes first.</p>
      </header>
      <ErrorNote>{error}</ErrorNote>
      {state.actions.filter(isWaiting).map((action) => (
        <div key={action.id} className="note note-calm row">
          <p>
            {action.status === "waiting_family"
              ? `Waiting for ${state.family_name} to answer.`
              : "One action is waiting for your answer."}
          </p>
          <button type="button" className="btn btn-small" onClick={() => setFocusId(action.id)}>
            Open
          </button>
        </div>
      ))}
      <div className="dash">
        <div className="dash-main stack-lg">
          <TaskCard
            runActive={runActive}
            onStarted={async () => {
              forget();
              await refresh();
            }}
          />
          <RunCard state={state} onOpen={setFocusId} />
        </div>
        <div className="dash-side stack-lg">
          <section className="account" aria-labelledby="account-title">
            <h2 id="account-title">Your account</h2>
            <p className="account-balance">Balance: {state.balance}</p>
            <p className="account-note">Practice money, not real</p>
            <p className="account-rule">
              Payments above {state.payment_limit} need {state.family_name} to agree as well.
            </p>
          </section>
          <Week state={state} />
        </div>
        <div className="dash-inbox">
          <Inbox messages={state.messages} />
        </div>
      </div>
      <StartOver
        onReset={(fresh) => {
          forget();
          set(fresh);
        }}
      />
    </div>
  );
}
