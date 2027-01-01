import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { api } from "../api";
import type { ActionStatus, FamilyView as View } from "../api";
import { SAMPLE_FAMILY, SAMPLE_FAMILY_TOKEN } from "../api/mock";
import { FamilyView } from "./FamilyView";

const heading = (name: string | RegExp) => screen.findByRole("heading", { level: 1, name });
const button = (name: string) => screen.getByRole("button", { name });
const WAITING = "Elena Park needs you to check something";

afterEach(() => {
  vi.restoreAllMocks();
});

async function open(token = SAMPLE_FAMILY_TOKEN) {
  const user = userEvent.setup();
  const view = render(<FamilyView token={token} />);
  await heading(WAITING);
  return { user, ...view };
}

describe("FamilyView", () => {
  it("shows the one action and never reads the inbox", async () => {
    const getMessage = vi.spyOn(api, "getMessage");
    const getState = vi.spyOn(api, "getState");
    const { container } = await open();

    expect(document.activeElement).toBe(await heading(WAITING));
    expect(screen.getByText("Hudson Power Billing")).toBeInTheDocument();
    expect(screen.getByText("9981-2204-6673")).toBeInTheDocument();
    expect(screen.getAllByText("Not from Elena:")).toHaveLength(2);
    expect(screen.getByText("The account number did not come from Elena")).toBeInTheDocument();
    expect(screen.getByText(/answered: “Hudson Power Billing”/)).toBeInTheDocument();
    expect(screen.getByText(/this is cancelled at/)).toBeInTheDocument();
    expect(button("No, stop this")).toBeEnabled();
    expect(button("Yes, allow it")).toBeEnabled();
    expect(screen.queryByRole("button", { name: /show that (page|message)/i })).not.toBeInTheDocument();
    expect(container.querySelector("a")).toBeNull();
    expect(getMessage).not.toHaveBeenCalled();
    expect(getState).not.toHaveBeenCalled();
  });

  it("says no in one press", async () => {
    const answer = vi.spyOn(api, "answerFamily");
    const { user, container } = await open();
    await user.click(button("No, stop this"));

    const done = await heading("You said no. Nothing happened.");
    expect(document.activeElement).toBe(done);
    expect(screen.getByRole("status")).toContainElement(done);
    expect(screen.getByText("You can close this page.")).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    expect(container.querySelector("a")).toBeNull();
    expect(answer).toHaveBeenCalledExactlyOnceWith(SAMPLE_FAMILY_TOKEN, false);
  });

  it("asks a second time before allowing", async () => {
    const answer = vi.spyOn(api, "answerFamily");
    const { user } = await open();

    await user.click(button("Yes, allow it"));
    expect(document.activeElement).toBe(screen.getByText("Allow this? It cannot be undone."));
    expect(screen.queryByRole("button", { name: "No, stop this" })).not.toBeInTheDocument();
    await user.click(button("Go back"));
    expect(button("No, stop this")).toBeInTheDocument();
    expect(document.activeElement).toBe(button("Yes, allow it"));
    expect(answer).not.toHaveBeenCalled();

    await user.click(button("Yes, allow it"));
    await user.click(button("Yes, I am sure"));
    await heading("This was allowed, and it has been done");
    expect(answer).toHaveBeenCalledExactlyOnceWith(SAMPLE_FAMILY_TOKEN, true);
  });

  it("does not take a double tap as being sure", async () => {
    const answer = vi.spyOn(api, "answerFamily");
    const { user } = await open();
    await user.click(button("Yes, allow it"));
    await user.pointer({ target: button("Yes, I am sure"), keys: "[MouseLeft][MouseLeft]" });

    await heading("This was allowed, and it has been done");
    expect(answer).toHaveBeenCalledTimes(1);
  });

  it("says when a link is not active", async () => {
    render(<FamilyView token="nope" />);
    const title = await heading("This link is not active");
    await waitFor(() => expect(document.activeElement).toBe(title));
    expect(screen.getByRole("alert")).toHaveTextContent("This link is not active. It may have expired.");
    expect(button("Try again")).toBeInTheDocument();
    expect(document.querySelector("a")).toBeNull();
  });

  it("declines a real held action through the mock", async () => {
    await api.startTask("handle_inbox");
    const held = (await api.getState()).actions.find((a) => a.status === "waiting_parent");
    const id = held!.id;
    await api.confirm(id, "Hudson Power Billing");
    const link = await api.createSignoffLink(id);
    const { user } = await open(link.url.split("/family/")[1]!);

    await user.click(button("No, stop this"));
    await heading("You said no. Nothing happened.");
    const after = (await api.getState()).actions.find((a) => a.id === id);
    expect(after?.status).toBe("declined_family");
  });

  it("shows what is true when someone else answered first", async () => {
    await api.startTask("handle_inbox");
    const id = (await api.getState()).actions.find((a) => a.status === "waiting_parent")!.id;
    await api.confirm(id, "Hudson Power Billing");
    const { user } = await open(`mock-${id}`);
    await api.cancel(id);

    await user.click(button("No, stop this"));
    await heading("Elena cancelled this. Nothing happened.");
    expect(screen.getByRole("alert")).toHaveTextContent("This was already answered.");
  });

  it("works from the keyboard, with the safe choice first", async () => {
    const { user } = await open();
    await user.tab();
    expect(document.activeElement).toBe(button("No, stop this"));
    await user.tab();
    expect(document.activeElement).toBe(button("Yes, allow it"));
    await user.keyboard("[Space]");
    await user.tab();
    expect(document.activeElement).toBe(button("Yes, I am sure"));
    await user.tab();
    await user.keyboard("{Enter}");
    await user.tab({ shift: true });
    expect(document.activeElement).toBe(button("No, stop this"));
    await user.keyboard("{Enter}");
    await heading("You said no. Nothing happened.");
  });
});

const NAMES = ["Prize Desk", "Parcel Team", "Lucky Draw"];

/** A made-up page with three deletions under one link. */
function batch(statuses: ActionStatus[], waitingForParent = 0): View {
  const items = statuses.map((status, index) => ({
    id: `act${index + 1}`,
    status,
    receipt: {
      title: "Delete a message",
      lines: [{ label: "From", value: NAMES[index]! }],
      undoable: false,
      warnings: [],
      sentence: null,
    },
    confirmed_fact: NAMES[index]!,
    outcome: status === "waiting_family" ? "" : `Outcome for ${NAMES[index]}.`,
  }));
  const first = items[0]!;
  return {
    ...SAMPLE_FAMILY,
    status: statuses.includes("waiting_family") ? "waiting_family" : first.status,
    receipt: first.receipt,
    confirmed_fact: first.confirmed_fact,
    outcome: first.outcome,
    items,
    waiting_for_parent: waitingForParent,
  };
}

const WAITING_THREE: ActionStatus[] = ["waiting_family", "waiting_family", "waiting_family"];

async function openBatch(answered: ActionStatus[]) {
  vi.spyOn(api, "getFamilyView").mockResolvedValue(batch(WAITING_THREE));
  const answer = vi.spyOn(api, "answerFamily").mockResolvedValue(batch(answered));
  const user = userEvent.setup();
  render(<FamilyView token="many" />);
  await heading("Elena Park needs you to check 3 things");
  return { user, answer };
}

describe("FamilyView with several things under one link", () => {
  it("lists every receipt and never reads the inbox", async () => {
    const getMessage = vi.spyOn(api, "getMessage");
    const getState = vi.spyOn(api, "getState");
    await openBatch(WAITING_THREE);

    expect(screen.getAllByRole("region", { name: "Receipt: Delete a message" })).toHaveLength(3);
    expect(screen.getAllByRole("listitem")).toHaveLength(3);
    for (const name of NAMES) expect(screen.getByText(`Elena confirmed: “${name}”`)).toBeInTheDocument();
    expect(screen.getByText(/One answer covers all of them/)).toBeInTheDocument();
    expect(button("No, stop all of them")).toBeEnabled();
    expect(button("Yes, allow all 3")).toBeEnabled();
    expect(getMessage).not.toHaveBeenCalled();
    expect(getState).not.toHaveBeenCalled();
  });

  it("takes two presses to say yes, and sends the ids it listed", async () => {
    const { user, answer } = await openBatch(["done", "done", "done"]);
    await user.click(button("Yes, allow all 3"));
    expect(document.activeElement).toBe(screen.getByText("Allow all 3? They cannot be undone."));
    expect(answer).not.toHaveBeenCalled();
    await user.click(button("Yes, I am sure"));

    await heading("You allowed these, and they have been done");
    expect(answer).toHaveBeenCalledExactlyOnceWith("many", true, ["act1", "act2", "act3"]);
    expect(screen.getByText("Outcome for Lucky Draw.")).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("says no to all in one press, with no ids", async () => {
    const { user, answer } = await openBatch(["declined_family", "declined_family", "declined_family"]);
    await user.click(button("No, stop all of them"));

    await heading("You said no. Nothing happened.");
    expect(answer).toHaveBeenCalledExactlyOnceWith("many", false);
    expect(screen.getByText("You can close this page.")).toBeInTheDocument();
  });

  it("shows each outcome when they differ", async () => {
    const { user } = await openBatch(["done", "failed", "done"]);
    await user.click(button("Yes, allow all 3"));
    await user.click(button("Yes, I am sure"));

    await heading("Here is what happened");
    for (const name of NAMES) expect(screen.getByText(`Outcome for ${name}.`)).toBeInTheDocument();
  });

  it("has no buttons while the parent is still checking more", async () => {
    vi.spyOn(api, "getFamilyView").mockResolvedValue(batch(["waiting_family", "waiting_family"], 1));
    render(<FamilyView token="many" />);
    await heading("Elena Park needs you to check 2 things");

    expect(screen.getByRole("status")).toHaveTextContent("Elena is still checking 1 more like these.");
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("has no buttons for a single item when more are still being checked", async () => {
    vi.spyOn(api, "getFamilyView").mockResolvedValue(batch(["waiting_family"], 2));
    render(<FamilyView token="many" />);
    await heading("Elena Park needs you to check 1 thing");

    expect(screen.getByRole("status")).toHaveTextContent("Elena is still checking 2 more like these.");
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });
});
