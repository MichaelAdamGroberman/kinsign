import { useEffect, useRef, useState } from "react";
import { api } from "../../api";
import type { State } from "../../api";
import { ErrorNote } from "../../components/Layout";
import { useDoing } from "../../hooks";

export function StartOver(props: { onReset: (state: State) => void }) {
  const [asking, setAsking] = useState(false);
  const doing = useDoing();
  const startButton = useRef<HTMLButtonElement>(null);
  const keepButton = useRef<HTMLButtonElement>(null);
  const wasAsking = useRef(false);

  useEffect(() => {
    if (asking) keepButton.current?.focus();
    else if (wasAsking.current) startButton.current?.focus();
    wasAsking.current = asking;
  }, [asking]);

  const reset = async () => {
    const ok = await doing.run(async () => props.onReset(await api.reset()));
    if (ok) setAsking(false);
  };

  return (
    <div className="stack">
      {asking ? (
        <div className="note stack" role="group" aria-label="Start over">
          <p>This clears everything the assistant did. Start over?</p>
          <div className="row">
            <button type="button" className="btn btn-danger" disabled={doing.busy} onClick={() => void reset()}>
              Yes, start over
            </button>
            <button type="button" className="btn" ref={keepButton} disabled={doing.busy} onClick={() => setAsking(false)}>
              No, keep it
            </button>
          </div>
        </div>
      ) : (
        <button type="button" className="btn btn-danger" ref={startButton} onClick={() => setAsking(true)}>
          Start over
        </button>
      )}
      <ErrorNote>{doing.error}</ErrorNote>
    </div>
  );
}
