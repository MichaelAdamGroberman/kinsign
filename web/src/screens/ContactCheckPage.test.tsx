import { act, render, screen, within } from "@testing-library/react";
import sample from "../../samples/contact-check.json";
import { api, ApiError } from "../api";
import type { ContactCheck, ContactCheckItem } from "../api";
import { Page } from "../components/Layout";
import { ContactCheckPage } from "./ContactCheckPage";

const check = sample as ContactCheck;

const group = (name: string) => screen.getByRole("region", { name });

/** The sample with one flagged item in place of all of them. */
function only(changes: Partial<ContactCheckItem>, status: ContactCheck["advice_status"] = "ready"): ContactCheck {
  const first = check.items.find((item) => item.id === "n02")!;
  return { ...check, advice_status: status, patterns: [], items: [{ ...first, ...changes }] };
}

describe("ContactCheckPage", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it("shows the sample with its contacts, patterns, flagged and normal groups", async () => {
    render(<ContactCheckPage />);
    const often = await screen.findByRole("region", { name: "People Elena talks to often" });
    expect(within(often).getByText("dana.park@mailbox.example")).toBeInTheDocument();
    expect(within(often).getByText("+1 201 555 0192")).toBeInTheDocument();

    const patterns = group("Patterns across messages");
    expect(patterns).toHaveTextContent(check.patterns[0]!.reason);
    expect(patterns).toHaveTextContent(/Text message from \+1 201 555 0193, Wednesday, December 30 at/);
    expect(patterns).not.toHaveTextContent(/\bn\d\d\b/);

    const flagged = group("Needs a second look");
    expect(flagged).toHaveTextContent("Voicemail");
    expect(flagged).toHaveTextContent("Says it is fromFirst Harbor Bank");
    expect(flagged).toHaveTextContent("It asks for money or gift cards");

    const normal = group("Looks normal");
    expect(within(normal).getAllByRole("listitem")).toHaveLength(check.items.filter((i) => !i.severity).length);
    expect(normal).toHaveTextContent("Email from Dana Park (dana.park@mailbox.example)");
    expect(screen.getByText(/This page uses made-up messages/)).toBeInTheDocument();
  });

  it("puts the severity in words, most severe first", async () => {
    render(<ContactCheckPage />);
    const flagged = await screen.findByRole("region", { name: "Needs a second look" });
    const words = within(flagged).getAllByText(/^(Worth knowing|Check first|Likely someone pretending)$/);
    expect(words.map((word) => word.textContent)).toEqual([
      "Likely someone pretending",
      "Likely someone pretending",
      "Likely someone pretending",
      "Likely someone pretending",
      "Check first",
      "Check first",
      "Worth knowing",
    ]);
  });

  it("never turns a stranger's words into HTML or a link", async () => {
    const body = '<a href="http://bad.example">click</a> http://bad.example/pay www.bad.example';
    vi.spyOn(api, "getContactCheck").mockResolvedValue(
      only({ body, subject: body, display_name: body, advice: body }),
    );
    render(<ContactCheckPage />);
    const flagged = await screen.findByRole("region", { name: "Needs a second look" });
    expect(flagged.querySelectorAll("a")).toHaveLength(0);
    expect(within(flagged).getAllByText(body).length).toBeGreaterThan(1);
  });

  it("shows Gemini's note only when there is something in it", async () => {
    vi.spyOn(api, "getContactCheck").mockResolvedValue(only({ advice: "" }));
    const { unmount } = render(<ContactCheckPage />);
    await screen.findByRole("region", { name: "Needs a second look" });
    expect(screen.queryByText("Gemini’s note")).not.toBeInTheDocument();
    unmount();

    const flags = [
      ...check.items.find((i) => i.id === "n02")!.flags,
      { code: "does_not_sound_like_them", severity: "warning", reason: "The wording is not like Dana", contact: "Dana Park", source: "gemini" } as const,
    ];
    vi.spyOn(api, "getContactCheck").mockResolvedValue(only({ advice: "Ask Dana by phone.", flags }));
    render(<ContactCheckPage />);
    const note = (await screen.findByText("Gemini’s note")).parentElement!;
    expect(note).toHaveTextContent("Ask Dana by phone.");
    expect(note).toHaveTextContent("The wording is not like Dana");
    expect(note).not.toHaveTextContent("It asks for money or gift cards");
  });

  it("shows no Gemini block when there is no Gemini", async () => {
    vi.spyOn(api, "getContactCheck").mockResolvedValue(only({ advice: "Left over." }, "unavailable"));
    render(<ContactCheckPage />);
    await screen.findByRole("region", { name: "Needs a second look" });
    expect(screen.queryByText("Gemini’s note")).not.toBeInTheDocument();
    expect(screen.queryByText("Left over.")).not.toBeInTheDocument();
  });

  it("asks again every three seconds only while Gemini is still reading", async () => {
    vi.useFakeTimers();
    const get = vi
      .spyOn(api, "getContactCheck")
      .mockResolvedValueOnce(only({}, "pending"))
      .mockResolvedValue(only({ advice: "Done reading." }));
    render(<ContactCheckPage />);
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(screen.getByText(/Gemini is still reading these/)).toBeInTheDocument();
    expect(get).toHaveBeenCalledTimes(1);
    await act(() => vi.advanceTimersByTimeAsync(3000));
    expect(get).toHaveBeenCalledTimes(2);
    expect(screen.getByText("Done reading.")).toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(9000));
    expect(get).toHaveBeenCalledTimes(2);
  });

  it("shows the problem when loading fails", async () => {
    vi.spyOn(api, "getContactCheck").mockRejectedValue(new ApiError(500, "The messages could not be checked."));
    render(<ContactCheckPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("The messages could not be checked.");
    expect(screen.queryByRole("region")).not.toBeInTheDocument();
    expect(screen.queryByText("Loading…")).not.toBeInTheDocument();
  });

  it("has a link in the main menu", () => {
    render(
      <Page where="contacts">
        <p>Page</p>
      </Page>,
    );
    const links = within(screen.getByRole("navigation", { name: "Main" })).getAllByRole("link");
    expect(links.map((link) => link.textContent)).toEqual(["Home", "Check a photo", "Check who it's from", "Try to trick it"]);
    expect(links[2]).toHaveAttribute("href", "/contacts");
    expect(links[2]).toHaveAttribute("aria-current", "page");
  });
});
