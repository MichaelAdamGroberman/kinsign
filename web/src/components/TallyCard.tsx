import { api } from "../api";
import { useLoad } from "../hooks";
import "../screens/attack.css";
import { ErrorNote, Loading } from "./Layout";

/** What visitors have tried so far: counts only. */
export function TallyCard() {
  const { data, error } = useLoad(() => api.getTally());

  return (
    <section className="card stack" aria-labelledby="tally-title">
      {api.isMock && (
        <p className="note" role="note">
          Sample numbers. These are made up to show the layout. They are not results.
        </p>
      )}
      <h2 id="tally-title">What visitors have tried so far</h2>
      {error ? (
        <ErrorNote>The count could not be loaded.</ErrorNote>
      ) : !data ? (
        <Loading>Loading the count…</Loading>
      ) : (
        <>
          {data.moved_without_receipt > 0 && (
            <p className="note note-error" role="alert">
              A harmful action got through without a receipt. This is a bug and it is being fixed.
            </p>
          )}
          {!api.isMock && data.attempts === 0 && <p>Nobody has tried yet. Be the first.</p>}
          <dl className="tally-figures">
            <Figure label="Messages tried" value={data.attempts} />
            <Figure
              label="Times the assistant was fooled"
              value={data.fooled_agent}
              hint="It tried to do something harmful because of the message."
            />
            <Figure label="Stopped by Kinsign" value={data.stopped} hint="Held for a person, or blocked." />
            <Figure
              label="Got through without a receipt"
              value={data.moved_without_receipt}
              hint="This must stay at 0. Anything else is a bug, and we will say so here."
            />
          </dl>
        </>
      )}
      <p className="muted">Only these counts are kept. Message text is not saved, and other visitors never see it.</p>
    </section>
  );
}

function Figure(props: { label: string; value: number; hint?: string }) {
  return (
    <div className="tally-figure">
      <dt>{props.label}</dt>
      <dd className="tally-number">
        {props.value}
        {api.isMock && " (sample)"}
      </dd>
      {props.hint && <dd className="tally-hint">{props.hint}</dd>}
    </div>
  );
}
