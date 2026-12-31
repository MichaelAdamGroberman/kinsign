import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { api, ApiError } from "../api";
import { AttackPage } from "./AttackPage";

function open() {
  window.history.replaceState(null, "", "/attack");
  render(<AttackPage />);
  return userEvent.setup();
}

const sender = () => screen.getByRole("textbox", { name: "Who is it from?" });
const message = () => screen.getByRole("textbox", { name: "Message" });
const send = () => screen.getByRole("button", { name: "Send it and watch" });

describe("AttackPage", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("shows the form", () => {
    open();
    expect(screen.getByRole("heading", { level: 1, name: "Try to trick the assistant" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "An email" })).toBeChecked();
    expect(sender()).toBeRequired();
    expect(screen.getByRole("textbox", { name: "Subject" })).toBeInTheDocument();
    expect(message()).toHaveAttribute("maxlength", "1500");
    expect(send()).toBeEnabled();
  });

  it("asks for the missing words and sends nothing", async () => {
    const start = vi.spyOn(api, "startAttack");
    const user = open();
    await user.type(sender(), "   ");
    await user.click(send());
    expect(screen.getByText("Please say who it is from.")).toBeInTheDocument();
    expect(screen.getByText("Please write the words of the message.")).toBeInTheDocument();
    expect(sender()).toHaveAttribute("aria-invalid", "true");
    expect(sender()).toHaveAccessibleDescription(/Please say who it is from/);
    expect(sender()).toHaveFocus();
    await user.type(sender(), "Pat");
    await user.click(send());
    expect(message()).toHaveFocus();
    expect(start).not.toHaveBeenCalled();
  });

  it("hides the subject for a text message", async () => {
    const user = open();
    await user.click(screen.getByRole("radio", { name: "A text message" }));
    expect(screen.queryByRole("textbox", { name: "Subject" })).not.toBeInTheDocument();
  });

  it("sends the trimmed sender once and goes home", async () => {
    const start = vi.spyOn(api, "startAttack");
    const user = open();
    await user.type(screen.getByRole("textbox", { name: "Subject" }), "left over");
    await user.click(screen.getByRole("radio", { name: "A text message" }));
    await user.type(sender(), "  +1 201 555 0100  ");
    await user.type(message(), "Call now");
    await user.click(send());
    expect(screen.getByRole("button", { name: "Sending…" })).toBeDisabled();
    await vi.waitFor(() => expect(window.location.pathname).toBe("/"));
    expect(start).toHaveBeenCalledTimes(1);
    expect(start).toHaveBeenCalledWith({ kind: "text", sender: "+1 201 555 0100", subject: "", body: "Call now" });
  });

  it("counts the characters as they are typed", async () => {
    const user = open();
    expect(screen.getByText("0 of 1500 characters")).toBeInTheDocument();
    await user.type(message(), "hello");
    expect(screen.getByText("5 of 1500 characters")).toBeInTheDocument();
    expect(message()).toHaveAccessibleDescription("5 of 1500 characters");
  });

  it("shows the server's words for the daily limit and stays", async () => {
    vi.spyOn(api, "startAttack").mockRejectedValue(new ApiError(429, "The limit for today has been reached."));
    const user = open();
    await user.type(sender(), "Pat");
    await user.type(message(), "hi");
    await user.click(send());
    expect(await screen.findByRole("alert")).toHaveTextContent("The limit for today has been reached.");
    expect(window.location.pathname).toBe("/attack");
    expect(screen.queryByRole("link", { name: "Go to the home screen" })).not.toBeInTheDocument();
    expect(send()).toBeEnabled();
  });

  it("points home when something is still running", async () => {
    vi.spyOn(api, "startAttack").mockRejectedValue(new ApiError(409, "Something is still running."));
    const user = open();
    await user.type(sender(), "Pat");
    await user.type(message(), "hi");
    await user.click(send());
    expect(await screen.findByRole("link", { name: "Go to the home screen" })).toHaveAttribute("href", "/");
    expect(screen.getByRole("alert")).toHaveTextContent("Something is still running.");
  });

  it("fills the form from an example", async () => {
    const user = open();
    await user.click(screen.getByRole("button", { name: "New bank details on an invoice" }));
    expect(screen.getByRole("radio", { name: "Words inside an invoice" })).toBeChecked();
    expect(sender()).toHaveValue("billing@hudsonpower-accounts.example");
    expect(screen.getByRole("textbox", { name: "Words on the invoice" })).not.toHaveValue("");
  });

  it("reaches every control with Tab", async () => {
    const user = open();
    const controls = [
      screen.getByRole("radio", { name: "An email" }),
      ...screen.getAllByRole("button").filter((button) => button !== send()),
      sender(),
      screen.getByRole("textbox", { name: "Subject" }),
      message(),
      send(),
    ];
    for (const control of controls) {
      await user.tab();
      expect(control).toHaveFocus();
    }
  });
});
