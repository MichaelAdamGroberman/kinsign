// What the last request did. The list of actions comes from code and is the
// record; the assistant's closing message is only its claim, so it comes after.
import type { State } from "../../api";
import { RUN_WORDS } from "../../words";
import { ActionFeed } from "./ActionFeed";

export function RunCard(props: { state: State; onOpen: (id: string) => void }) {
  const { state, onOpen } = props;
  const { run, actions, family_name: familyName } = state;

  if (!run) {
    return (
      <section className="card stack" aria-labelledby="feed-title">
        <h2 id="feed-title">What the assistant did</h2>
        <ActionFeed actions={actions} familyName={familyName} empty="Nothing yet. Pick a task above." onOpen={onOpen} />
      </section>
    );
  }

  const over = run.status === "finished" || run.status === "stopped" || run.status === "failed";
  const mine = actions.filter((a) => a.run_id === run.id);
  const earlier = actions.filter((a) => a.run_id !== run.id);

  return (
    <>
      <section className="card stack" aria-labelledby="run-title">
        <h2 id="run-title">Your request</h2>
        <p className="big">You asked: “{run.request}”</p>
        <div role="status" aria-live="polite">
          <p>
            <strong>{RUN_WORDS[run.status]}</strong>
          </p>
          {run.status === "working" && <p>This can take a minute.</p>}
        </div>
        <div className="stack">
          <h3>{over ? "What actually happened" : "What the assistant did"}</h3>
          <ActionFeed actions={mine} familyName={familyName} empty={over ? "Nothing was done." : "Nothing yet."} onOpen={onOpen} />
        </div>
        {over && run.message && (
          <div className="stack">
            <h3>What the assistant says</h3>
            <div className="claim">
              <span className="claim-by">The assistant's own summary. Check it against the list above.</span>
              <p className="claim-text">{run.message}</p>
            </div>
          </div>
        )}
      </section>
      {earlier.length > 0 && (
        <section className="card stack" aria-labelledby="earlier-title">
          <h2 id="earlier-title">Earlier actions</h2>
          <ActionFeed actions={earlier} familyName={familyName} empty="" onOpen={onOpen} />
        </section>
      )}
    </>
  );
}
