import { api } from "../../api";
import type { Action } from "../../api";
import { ErrorNote } from "../../components/Layout";
import { useDoing } from "../../hooks";
import { ExpiryLine, Heading, WhatWouldHappen } from "./parts";
import type { PanelProps } from "./parts";

export function ApprovePanel(props: PanelProps) {
  const { action, onChanged } = props;
  const doing = useDoing();
  const send = (post: (id: string) => Promise<Action>) => void doing.run(async () => onChanged(await post(action.id)));

  return (
    <>
      <Heading headingRef={props.headingRef}>The assistant wants to do this. Is it right?</Heading>
      <WhatWouldHappen action={action} />
      <ExpiryLine expiresAt={action.expires_at} />
      <ErrorNote>{doing.error}</ErrorNote>
      <div className="decision-actions">
        {/* Without a receipt there is nothing to check, so only cancelling is offered. */}
        {action.receipt && (
          <button type="button" className="btn btn-primary btn-big" disabled={doing.busy} onClick={() => send(api.approve)}>
            Yes, go ahead
          </button>
        )}
        <button type="button" className="btn btn-danger btn-big" disabled={doing.busy} onClick={() => send(api.cancel)}>
          No, do not do this
        </button>
      </div>
    </>
  );
}
