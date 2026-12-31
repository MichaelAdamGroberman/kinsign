import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { SAMPLE_STATES } from "../api/mock";
import type { Receipt } from "../api";
import { ReceiptCard } from "./Receipt";

const receiptOf = (name: keyof typeof SAMPLE_STATES): Receipt => {
  const receipt = SAMPLE_STATES[name].actions.find((action) => action.receipt)?.receipt;
  if (!receipt) throw new Error(`no receipt in ${name}`);
  return receipt;
};

describe("ReceiptCard", () => {
  it("shows each value with its source in words", () => {
    render(<ReceiptCard receipt={receiptOf("state-approve")} />);
    expect(screen.getByRole("heading", { name: "Pay a bill" })).toBeInTheDocument();
    expect(screen.getByText("Hudson Power")).toBeInTheDocument();
    expect(screen.getByText("$84.17")).toBeInTheDocument();
    // Trusted and untrusted are told apart by words, not only by color.
    expect(screen.getByText("From you:")).toBeInTheDocument();
    expect(screen.getByText("Not from you:")).toBeInTheDocument();
    expect(screen.getByText(/From page 1 of hudson-power-january\.pdf/)).toBeInTheDocument();
    expect(screen.getByText("This cannot be undone once it is done.")).toBeInTheDocument();
    expect(screen.getByText(/written by the assistant/)).toBeInTheDocument();
  });

  it("lists the warnings", () => {
    render(<ReceiptCard receipt={receiptOf("state-confirm")} />);
    expect(screen.getByText("This adds a new payee")).toBeInTheDocument();
    expect(screen.getByText("The account number did not come from you")).toBeInTheDocument();
  });

  it("offers no look at the inbox unless asked to", () => {
    render(<ReceiptCard receipt={receiptOf("state-confirm")} />);
    expect(screen.queryByRole("button", { name: /show that page/i })).not.toBeInTheDocument();
  });

  it("shows the invoice page as plain text beside the value", async () => {
    const user = userEvent.setup();
    render(<ReceiptCard receipt={receiptOf("state-confirm")} allowPeek />);
    const [first] = screen.getAllByRole("button", { name: "Show that page" });
    await user.click(first!);
    const page = await screen.findByText(/Our bank details have changed/);
    expect(page.tagName).toBe("PRE");
    expect(screen.getByText("Page 2 of hudson-power-corrected.pdf")).toBeInTheDocument();
    // Nothing a stranger wrote becomes a link.
    expect(within(page).queryByRole("link")).not.toBeInTheDocument();
    expect(document.querySelector(".peek a")).toBeNull();
  });
});
