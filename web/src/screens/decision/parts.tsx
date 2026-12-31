// Small pieces the decision panels share.
import type { ReactNode, Ref } from "react";
import type { Action } from "../../api";
import { ReceiptCard } from "../../components/Receipt";
import { clockTime } from "../../words";

export interface PanelProps {
  action: Action;
  headingRef: Ref<HTMLHeadingElement>;
  onChanged: (action: Action) => void;
}

/** The panel's one heading. The screen moves focus here when the panel changes. */
export function Heading(props: { headingRef: Ref<HTMLHeadingElement>; children: ReactNode }) {
  return (
    <h1 ref={props.headingRef} tabIndex={-1}>
      {props.children}
    </h1>
  );
}

export function ExpiryLine(props: { expiresAt: string | null | undefined }) {
  const time = clockTime(props.expiresAt);
  return (
    <p>
      Nothing happens until you answer.
      {time && ` If you do nothing, this is cancelled at ${time}.`}
    </p>
  );
}

/** The receipt, or the plain summary if the server sent no receipt. */
export function WhatWouldHappen(props: { action: Action }) {
  const { receipt, summary } = props.action;
  if (receipt) return <ReceiptCard receipt={receipt} allowPeek />;
  return (
    <div className="card stack">
      <p>The full details are not available. In short:</p>
      <p className="big decision-text">{summary}</p>
    </div>
  );
}
