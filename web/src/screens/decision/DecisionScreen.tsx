// The one screen a parent sees while a held action needs an answer, and right
// after. What is drawn comes only from the latest action the server sent.
import { useEffect, useRef } from "react";
import type { Action, State } from "../../api";
import { ApprovePanel } from "./ApprovePanel";
import { ConfirmPanel } from "./ConfirmPanel";
import { FamilyWaitPanel } from "./FamilyWaitPanel";
import { OutcomePanel } from "./OutcomePanel";
import "./decision.css";

export interface DecisionScreenProps {
  /** The action in focus. It may be waiting, or already settled. */
  action: Action;
  /** For the parent's and family member's names. */
  state: State;
  /** Call with the action a POST returned. The parent view then loads the state again. */
  onChanged: (action: Action) => void;
  /** The person pressed "Back to home". */
  onDone: () => void;
}

type Panel = "approve" | "confirm" | "family" | "outcome";

function panelFor(action: Action): Panel {
  if (action.status === "waiting_family") return "family";
  if (action.status !== "waiting_parent") return "outcome";
  // Anything that is not a plain approval goes to the question panel, which
  // never draws the receipt. A surprise value must not give the answer away.
  return action.decision === "hold_approve" ? "approve" : "confirm";
}

export function DecisionScreen(props: DecisionScreenProps) {
  const { action, state, onChanged, onDone } = props;
  const panel = panelFor(action);
  const heading = useRef<HTMLHeadingElement>(null);
  const shown = `${action.id}:${panel}:${action.status}`;

  useEffect(() => {
    heading.current?.focus();
  }, [shown]);

  const shared = { action, headingRef: heading, onChanged };
  return (
    <div className="narrow stack-lg decision">
      {panel === "approve" && <ApprovePanel key={action.id} {...shared} />}
      {panel === "confirm" && <ConfirmPanel key={action.id} {...shared} />}
      {panel === "family" && <FamilyWaitPanel
          key={action.id}
          {...shared}
          actions={state.actions}
          familyName={state.family_name}
          onDone={onDone}
        />}
      {panel === "outcome" && (
        <OutcomePanel key={action.id} action={action} headingRef={heading} familyName={state.family_name} onDone={onDone} />
      )}
    </div>
  );
}
