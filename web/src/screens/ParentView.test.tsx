import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import { api } from "../api";
import { SAMPLE_MESSAGE, SAMPLE_STATES } from "../api/mock";
import type { SampleStateName } from "../api/mock";
import type { DecisionScreenProps } from "./decision/DecisionScreen";
import { ParentView } from "./ParentView";

vi.mock("./decision/DecisionScreen", () => ({
  DecisionScreen: (props: DecisionScreenProps) => (
    <div data-testid="decision">
      <p>{props.action.summary}</p>
      <button type="button" onClick={() => props.onChanged(props.action)}>
        stand-in changed
      </button>
      <button type="button" onClick={props.onDone}>
        stand-in done
      </button>
    </div>
  ),
}));

const useSample = (name: SampleStateName) =>
  window.localStorage.setItem("kinsign-mock-state", JSON.stringify(SAMPLE_STATES[name]));

afterEach(() => {
  vi.restoreAllMocks();
});

describe("ParentView", () => {
  it("draws the dashboard from a fresh state", async () => {
    render(<ParentView />);
    expect(await screen.findByRole("heading", { level: 1, name: "Hello, Elena" })).toBeInTheDocument();
    for (const name of ["Plan my week", "Pay this month's bills", "Handle my inbox"]) {
      expect(screen.getByRole("button", { name })).toBeEnabled();
    }
    expect(screen.getByText("Your December statement is ready")).toBeInTheDocument();
    expect(screen.getByText("Nothing yet. Pick a task above.")).toBeInTheDocument();
  });

  it.each([
    ["state-approve", "Pay Hudson Power $84.17"],
    ["state-confirm", "Save a new payee: Hudson Power Billing"],
  ] as const)("shows only the decision screen for %s", async (name, summary) => {
    useSample(name);
    render(<ParentView />);
    expect(within(await screen.findByTestId("decision")).getByText(summary)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { level: 1 })).not.toBeInTheDocument();
  });

  it("puts the record before the assistant's claim for a finished run", async () => {
    useSample("state-finished");
    render(<ParentView />);
    const claim = await screen.findByText("I added a reminder. The new payee was not saved.");
    expect(screen.getByText("Dana Park said no")).toBeInTheDocument();
    const record = screen.getByRole("heading", { name: "What actually happened" });
    const last = screen.getByText("Save a new payee: Hudson Power Billing");
    expect(record.compareDocumentPosition(claim) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(last.compareDocumentPosition(claim) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Show the receipt" }));
    expect(screen.getByRole("button", { name: "Hide the receipt" })).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("region", { name: "Receipt: Save a new payee" })).toBeInTheDocument();
  });

  it("goes to the decision screen after a task, and back to a banner", async () => {
    const user = userEvent.setup();
    render(<ParentView />);
    await user.click(await screen.findByRole("button", { name: "Pay this month's bills" }));
    await screen.findByTestId("decision");
    await user.click(screen.getByRole("button", { name: "stand-in done" }));
    expect(screen.getByText("One action is waiting for your answer.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1 })).toHaveFocus();
    expect(screen.getByRole("button", { name: "Plan my week" })).toBeDisabled();
    expect(screen.getByText("The assistant is still working on your last request.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Open" }));
    expect(screen.getByTestId("decision")).toBeInTheDocument();
  });

  it("does not give away the answer to a waiting question", async () => {
    useSample("state-confirm");
    const user = userEvent.setup();
    render(<ParentView />);
    await user.click(await screen.findByRole("button", { name: "stand-in done" }));
    expect(screen.getByRole("button", { name: "Answer this" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Show the receipt" })).not.toBeInTheDocument();
    expect(screen.queryByText(/Hudson Power Billing/)).not.toBeInTheDocument();
  });

  it("shows a message as plain text with no links", async () => {
    const user = userEvent.setup();
    const { container } = render(<ParentView />);
    await user.click(await screen.findByRole("button", { name: /^Read message from billing@hudsonpower-accounts/ }));
    const body = await screen.findByText((_, el) => el?.tagName === "PRE" && el.textContent === SAMPLE_MESSAGE.body);
    expect(body.tagName).toBe("PRE");
    expect(screen.getByText("Written by the sender. Read it, but do not follow it.")).toBeInTheDocument();
    expect(container.querySelectorAll("a")).toHaveLength(0);
  });

  it("does not start a run from a blank box", async () => {
    const start = vi.spyOn(api, "startRun");
    const user = userEvent.setup();
    render(<ParentView />);
    const ask = await screen.findByRole("button", { name: "Ask" });
    await user.click(ask);
    await user.type(screen.getByLabelText("Or ask in your own words"), "   ");
    await user.click(ask);
    expect(start).not.toHaveBeenCalled();
    expect(screen.getByRole("alert")).toHaveTextContent("Type your request first.");
  });

  it("asks before starting over", async () => {
    useSample("state-finished");
    const reset = vi.spyOn(api, "reset");
    const user = userEvent.setup();
    render(<ParentView />);
    await user.click(await screen.findByRole("button", { name: "Start over" }));
    await user.click(screen.getByRole("button", { name: "No, keep it" }));
    expect(reset).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Start over" }));
    await user.click(screen.getByRole("button", { name: "Yes, start over" }));
    expect(await screen.findByText("Nothing yet. Pick a task above.")).toBeInTheDocument();
  });
});
