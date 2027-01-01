import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../api";
import type { Action, SignoffLink } from "../../api";
import { ErrorNote, Loading } from "../../components/Layout";
import { useDoing } from "../../hooks";
import { BATCH_TOOLS, clockTime } from "../../words";
import { Heading, WhatWouldHappen } from "./parts";
import type { PanelProps } from "./parts";
import { QrCode } from "./QrCode";

const COPY_FAILED = "Could not copy. Select the link and copy it yourself.";

// One link per action, kept for as long as the page is open, so going back to
// the home screen and opening the action again does not ask for a second link.
const links = new Map<string, SignoffLink>();

/** For tests, which reuse the same sample action. */
export const forgetLinks = (): void => links.clear();

/**
 * The card with the link for the family member. The link is asked for once per
 * action: the screen keys this panel by action id, and the ref stops a second
 * request from a repeated effect or a redraw.
 */
function SendLink(props: { actionId: string; linkKey: string; familyName: string }) {
  const { actionId, linkKey, familyName } = props;
  const [link, setLink] = useState<SignoffLink | undefined>(() => links.get(linkKey));
  const [copied, setCopied] = useState<"yes" | "failed">();
  const { busy, error, run } = useDoing();
  const asked = useRef(false);

  const ask = useCallback(
    () =>
      void run(async () => {
        const made = await api.createSignoffLink(actionId);
        links.set(linkKey, made);
        setLink(made);
      }),
    [actionId, linkKey, run],
  );

  useEffect(() => {
    if (asked.current || links.has(linkKey)) return;
    asked.current = true;
    ask();
  }, [ask]);

  const copy = async (url: string) => {
    setCopied(undefined);
    try {
      await navigator.clipboard.writeText(url);
      setCopied("yes");
    } catch {
      setCopied("failed");
    }
  };

  return (
    <section className="card stack">
      <h2>Send this to {familyName}</h2>
      {busy && <Loading>Making the link…</Loading>}
      <ErrorNote>{error}</ErrorNote>
      {error && (
        <button type="button" className="btn decision-full" onClick={ask}>
          Try again
        </button>
      )}
      {link && (
        <>
          <input
            className="input"
            readOnly
            aria-label={`Link for ${familyName}`}
            value={link.url}
            onFocus={(event) => event.currentTarget.select()}
          />
          <button type="button" className="btn btn-primary decision-full" onClick={() => void copy(link.url)}>
            Copy the link
          </button>
          <p role="status">{copied === "yes" ? "Copied" : copied === "failed" ? COPY_FAILED : ""}</p>
          <QrCode value={link.url} label={`QR code with the link for ${familyName}`} />
          <p>
            They can scan this with a phone camera. The link stops working at {clockTime(link.expires_at)}.
          </p>
        </>
      )}
    </section>
  );
}

/** The actions that go to the family member together with this one, itself included. */
function batchOf(action: Action, actions: Action[]): Action[] {
  if (!BATCH_TOOLS.has(action.tool) || action.decision !== "hold_confirm_family") return [action];
  return actions.filter(
    (other) => other.run_id === action.run_id && other.tool === action.tool && other.decision === action.decision,
  );
}

/** Shown in place of the link while the parent still has some of the batch to check. */
function CheckRestFirst(props: { left: number; familyName: string; onNext: () => void }) {
  const { left, familyName, onNext } = props;
  return (
    <section className="card stack">
      <h2>Check the rest first</h2>
      <p>
        {left === 1
          ? `There is 1 more like this for you to check. When you have checked it, ${familyName} gets one link for all of them.`
          : `There are ${left} more like this for you to check. When you have checked them all, ${familyName} gets one link for all of them.`}
      </p>
      <button type="button" className="btn btn-primary decision-full" onClick={onNext}>
        Check the next one
      </button>
    </section>
  );
}

export function FamilyWaitPanel(
  props: PanelProps & { actions: Action[]; familyName: string; onDone: () => void },
) {
  const { action, actions, familyName, onChanged } = props;
  const cancelling = useDoing();
  const batch = batchOf(action, actions);
  const withParent = batch.filter((other) => other.status === "waiting_parent").length;
  const withFamily = batch.filter((other) => other.status === "waiting_family").length;

  return (
    <>
      <Heading headingRef={props.headingRef}>Thank you. Now {familyName} needs to agree</Heading>
      {action.confirmed_fact && <p className="note note-good decision-text">You confirmed: {action.confirmed_fact}</p>}
      <WhatWouldHappen action={action} />
      {withParent > 0 ? (
        <CheckRestFirst left={withParent} familyName={familyName} onNext={props.onDone} />
      ) : (
        <>
          {withFamily > 1 && (
            <p className="note note-calm decision-text">
              This one link covers all {withFamily}. {familyName} will see every one and gives one answer.
            </p>
          )}
          <SendLink
            actionId={action.id}
            linkKey={`${action.run_id}/${action.id}/${action.created_at}`}
            familyName={familyName}
          />
        </>
      )}
      <p>You can still cancel while you wait.</p>
      <ErrorNote>{cancelling.error}</ErrorNote>
      <div className="decision-actions">
        <button
          type="button"
          className="btn btn-danger"
          disabled={cancelling.busy}
          onClick={() => void cancelling.run(async () => onChanged(await api.cancel(action.id)))}
        >
          Cancel this
        </button>
        <button type="button" className="btn btn-quiet" onClick={props.onDone}>
          Back to home
        </button>
      </div>
    </>
  );
}
