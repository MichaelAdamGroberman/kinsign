// A check that the parent knows what is about to happen. This panel must not
// show the receipt's lines, warnings or sentence, or the action's summary:
// any of them would give the answer away.
import { useState } from "react";
import { api } from "../../api";
import type { Action } from "../../api";
import { ErrorNote } from "../../components/Layout";
import { useDoing } from "../../hooks";
import { ExpiryLine, Heading } from "./parts";
import type { PanelProps } from "./parts";

export function ConfirmPanel(props: PanelProps) {
  const { action, onChanged } = props;
  const { question, receipt } = action;
  const [pick, setPick] = useState<string>();
  const doing = useDoing();
  const send = (post: () => Promise<Action>) => void doing.run(async () => onChanged(await post()));

  return (
    <>
      <Heading headingRef={props.headingRef}>One question before anything happens</Heading>
      {receipt && <p className="big decision-text">The assistant wants to: {receipt.title}</p>}
      {question && (
        <fieldset className="choices">
          <legend>{question.prompt}</legend>
          {question.options.map((option) => (
            <label key={option} className="choice">
              <input
                type="radio"
                name={`answer-${action.id}`}
                value={option}
                checked={pick === option}
                onChange={() => setPick(option)}
              />
              <span className="decision-text">{option}</span>
            </label>
          ))}
        </fieldset>
      )}
      <p className="muted">
        Pick what you believe is about to happen. If your answer is different from what the assistant was about to do, it
        is cancelled and nothing happens.
      </p>
      <ExpiryLine expiresAt={action.expires_at} />
      <ErrorNote>{doing.error}</ErrorNote>
      <div className="decision-actions">
        {question && (
          <button
            type="button"
            className="btn btn-primary btn-big"
            disabled={doing.busy || pick === undefined}
            onClick={() => {
              if (pick !== undefined) send(() => api.confirm(action.id, pick));
            }}
          >
            This is my answer
          </button>
        )}
        <button type="button" className="btn btn-danger" disabled={doing.busy} onClick={() => send(() => api.cancel(action.id))}>
          Cancel this instead
        </button>
      </div>
    </>
  );
}
