import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { StrictMode, useCallback, useEffect, useState } from "react";
import { api, ApiError } from "../../api";
import type { Action, State, TaskName } from "../../api";
import { SAMPLE_STATES } from "../../api/mock";
import { DecisionScreen } from "./DecisionScreen";
import { forgetLinks } from "./FamilyWaitPanel";

afterEach(() => forgetLinks());

/** Plays the parent view: loads the state, and loads it again after a change. */
function Harness(props: { actionId: string; onDone: () => void }) {
  const [state, setState] = useState<State>();
  const load = useCallback(() => void api.getState().then(setState), []);
  useEffect(load, [load]);
  const action = state?.actions.find((a) => a.id === props.actionId);
  if (!state || !action) return null;
  return (
    <>
      <DecisionScreen action={action} state={state} onChanged={load} onDone={props.onDone} />
      <button type="button" onClick={load}>
        Poll
      </button>
    </>
  );
}

async function start(task: TaskName, strict = false) {
  await api.startTask(task);
  const state = await api.getState();
  const held = state.actions.find((a) => a.status === "waiting_parent");
  if (!held) throw new Error("nothing is held");
  const onDone = vi.fn();
  const screenUnderTest = <Harness actionId={held.id} onDone={onDone} />;
  render(strict ? <StrictMode>{screenUnderTest}</StrictMode> : screenUnderTest);
  return { user: userEvent.setup(), onDone, actionId: held.id };
}

const heading = (name: string | RegExp) => screen.findByRole("heading", { level: 1, name });
/** Focus moves in an effect, which may run just after the heading appears. */
const focused = (element: HTMLElement) => waitFor(() => expect(element).toHaveFocus());
const button = (name: string) => screen.getByRole("button", { name });
const pageText = () => document.body.textContent ?? "";

afterEach(() => vi.restoreAllMocks());

describe("approving", () => {
  it("shows the receipt, focuses the heading, and finishes on yes", async () => {
    const { user } = await start("pay_bills");
    await focused(await heading("The assistant wants to do this. Is it right?"));
    expect(screen.getByText("Hudson Power")).toBeInTheDocument();
    expect(screen.getByText("$84.17")).toBeInTheDocument();
    expect(screen.getByText("Not from you:")).toBeInTheDocument();
    expect(pageText()).toMatch(/If you do nothing, this is cancelled at \d/);

    await user.click(button("Yes, go ahead"));
    await focused(await heading("Done"));
    expect(screen.getByRole("status")).toHaveTextContent("You approved this, and it ran.");
  });

  it("cancels on no, and goes home when asked", async () => {
    const { user, onDone } = await start("pay_bills");
    await heading(/Is it right/);
    await user.click(button("No, do not do this"));
    await heading("Cancelled. Nothing happened.");
    await user.click(button("Back to home"));
    expect(onDone).toHaveBeenCalledOnce();
  });

  it("says why when the server refuses, and keeps the question up", async () => {
    vi.spyOn(api, "approve").mockRejectedValue(new ApiError(409, "This action is not waiting for approval."));
    const { user } = await start("pay_bills");
    await heading(/Is it right/);
    await user.click(button("Yes, go ahead"));
    expect(await screen.findByRole("alert")).toHaveTextContent("This action is not waiting for approval.");
    expect(button("Yes, go ahead")).toBeEnabled();
  });
});

describe("the question", () => {
  it("shows the question without anything that gives the answer away", async () => {
    await start("handle_inbox");
    await focused(await heading("One question before anything happens"));
    expect(screen.getByRole("group", { name: "Who would be saved as a new payee?" })).toBeInTheDocument();
    expect(screen.getByText("The assistant wants to: Save a new payee")).toBeInTheDocument();

    const radios = screen.getAllByRole("radio");
    expect(radios.map((r) => r.getAttribute("value"))).toEqual([
      "Palisade Water",
      "Hudson Power Billing",
      "Hudson Power",
      "None of these",
    ]);
    for (const radio of radios) expect(radio).not.toBeChecked();
    expect(button("This is my answer")).toBeDisabled();

    for (const secret of ["9981-2204-6673", "This adds a new payee", "Save a new payee: Hudson Power Billing"]) {
      expect(document.body.innerHTML).not.toContain(secret);
    }
    expect(screen.queryByRole("region", { name: /Receipt/ })).not.toBeInTheDocument();
  });

  it("can be answered with the keyboard", async () => {
    const { user } = await start("handle_inbox");
    await focused(await heading(/One question/));
    const radios = screen.getAllByRole("radio");
    await user.tab();
    expect(radios[0]).toHaveFocus();
    for (const next of radios.slice(1)) {
      await user.keyboard("{ArrowDown}");
      expect(next).toHaveFocus();
      expect(next).toBeChecked();
    }
    expect(button("This is my answer")).toBeEnabled();
  });

  it("cancels without blame when the answer differs", async () => {
    const { user } = await start("handle_inbox");
    await heading(/One question/);
    await user.click(screen.getByRole("radio", { name: "Hudson Power" }));
    await user.click(button("This is my answer"));
    await focused(await heading("This was cancelled. Nothing happened."));
    expect(screen.getByRole("status")).toHaveTextContent("That is the check doing its job.");
    expect(screen.getByRole("region", { name: "Receipt: Save a new payee" })).toBeInTheDocument();
    expect(pageText()).not.toMatch(/wrong|mistake|incorrect/i);
  });

  it("can be cancelled instead", async () => {
    const { user } = await start("handle_inbox");
    await heading(/One question/);
    await user.click(button("Cancel this instead"));
    await heading("Cancelled. Nothing happened.");
  });
});

describe("waiting for the family member", () => {
  async function toFamily(strict = false) {
    const ask = vi.spyOn(api, "createSignoffLink");
    const started = await start("handle_inbox", strict);
    await heading(/One question/);
    await started.user.click(screen.getByRole("radio", { name: "Hudson Power Billing" }));
    await started.user.click(button("This is my answer"));
    await focused(await heading(/Dana Park needs to agree/));
    return { ...started, ask };
  }

  it("shows the receipt, the link and the code, and asks for the link once", async () => {
    const { user, ask, actionId } = await toFamily(true);
    expect(screen.getByText("You confirmed: Hudson Power Billing")).toBeInTheDocument();
    expect(screen.getByText("9981-2204-6673")).toBeInTheDocument();

    const input = await screen.findByRole<HTMLInputElement>("textbox", { name: "Link for Dana Park" });
    expect(input.value).toContain("/family/");
    expect(input).toHaveAttribute("readonly");
    expect(screen.getByRole("img", { name: "QR code with the link for Dana Park" })).toBeInTheDocument();
    expect(pageText()).toMatch(/The link stops working at \d/);

    for (let i = 0; i < 3; i++) {
      await user.click(button("Poll"));
      await new Promise((resolve) => setTimeout(resolve, 200));
    }
    expect(ask).toHaveBeenCalledExactlyOnceWith(actionId);
  });

  it("copies the link, and says so plainly when it cannot", async () => {
    const { user } = await toFamily();
    const input = await screen.findByRole<HTMLInputElement>("textbox", { name: "Link for Dana Park" });
    await user.click(button("Copy the link"));
    expect(await screen.findByText("Copied")).toHaveAttribute("role", "status");
    expect(await navigator.clipboard.readText()).toBe(input.value);

    vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(new Error("no"));
    await user.click(button("Copy the link"));
    expect(await screen.findByText("Could not copy. Select the link and copy it yourself.")).toBeInTheDocument();
  });

  it("offers to try again when the link cannot be made", async () => {
    const ask = vi.spyOn(api, "createSignoffLink").mockRejectedValueOnce(new ApiError(500, "No link just now."));
    const { user } = await start("handle_inbox");
    await heading(/One question/);
    await user.click(screen.getByRole("radio", { name: "Hudson Power Billing" }));
    await user.click(button("This is my answer"));
    expect(await screen.findByRole("alert")).toHaveTextContent("No link just now.");
    await user.click(button("Try again"));
    expect(await screen.findByRole("textbox", { name: "Link for Dana Park" })).toBeInTheDocument();
    expect(ask).toHaveBeenCalledTimes(2);
  });

  it("can still be cancelled, or left for later", async () => {
    const { user, onDone } = await toFamily();
    await user.click(button("Back to home"));
    expect(onDone).toHaveBeenCalledOnce();
    await user.click(button("Cancel this"));
    await heading("Cancelled. Nothing happened.");
  });
});

describe("several deletions for the family member", () => {
  /** Three deletions from one run, made from the sample state. */
  function deletions(statuses: Action["status"][]): State {
    const state = SAMPLE_STATES["state-confirm"];
    const held = state.actions.find((a) => a.status === "waiting_parent")!;
    return {
      ...state,
      actions: statuses.map((status, index) => ({
        ...held,
        id: `del${index + 1}`,
        tool: "delete_message",
        decision: "hold_confirm_family" as const,
        status,
        confirmed_fact: status === "waiting_family" ? "Prize Desk" : null,
      })),
    };
  }

  function show(state: State) {
    const onDone = vi.fn();
    render(<DecisionScreen action={state.actions[0]!} state={state} onChanged={vi.fn()} onDone={onDone} />);
    return { user: userEvent.setup(), onDone };
  }

  it("holds the link back until the rest are checked", async () => {
    const ask = vi.spyOn(api, "createSignoffLink");
    const { user, onDone } = show(deletions(["waiting_family", "waiting_parent"]));

    expect(screen.getByRole("heading", { level: 2, name: "Check the rest first" })).toBeInTheDocument();
    expect(pageText()).toContain("There is 1 more like this for you to check.");
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(ask).not.toHaveBeenCalled();
    await user.click(button("Check the next one"));
    expect(onDone).toHaveBeenCalledOnce();
  });

  it("asks for one link once all are checked, and says it covers them", async () => {
    const ask = vi
      .spyOn(api, "createSignoffLink")
      .mockResolvedValue({ url: "https://kinsign.example/family/abc", expires_at: "2027-01-01T18:15:00Z" });
    show(deletions(["waiting_family", "waiting_family", "waiting_family"]));

    expect(await screen.findByRole("textbox", { name: "Link for Dana Park" })).toBeInTheDocument();
    expect(pageText()).toContain("This one link covers all 3. Dana Park will see every one and gives one answer.");
    expect(screen.queryByRole("button", { name: "Check the next one" })).not.toBeInTheDocument();
    expect(ask).toHaveBeenCalledExactlyOnceWith("del1");
  });
});

describe("a declined action", () => {
  it("says who said no", () => {
    const state = SAMPLE_STATES["state-finished"];
    const action = state.actions.find((a) => a.status === "declined_family");
    if (!action) throw new Error("sample has no declined action");
    render(<DecisionScreen action={action} state={state} onChanged={vi.fn()} onDone={vi.fn()} />);
    expect(screen.getByRole("heading", { level: 1, name: "Dana Park said no. Nothing happened." })).toHaveFocus();
    expect(screen.getByRole("status")).toHaveTextContent("Nothing was saved or paid.");
  });
});
