import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { api, ApiError } from "../api";
import { SAMPLE_PHOTO_CHECK } from "../api/mock";
import { canvasWork } from "../photo";
import type { Picture } from "../photo";
import { parseRoute } from "../router";
import { CheckPage } from "./CheckPage";

const PICTURE: Picture = {
  draw: () => ({ jpeg: () => "data:image/jpeg;base64,QUJD", qrValues: async () => [] }),
};

function open() {
  window.history.replaceState(null, "", "/check");
  const view = render(<CheckPage />);
  return { ...view, user: userEvent.setup() };
}

const photo = () => new File(["x"], "letter.jpg", { type: "image/jpeg" });
const fileBox = () => screen.getByLabelText("Choose a photo");
const resultHeading = () => screen.findByRole("heading", { level: 2, name: "This looks like a scam." });

function camera(getUserMedia: () => Promise<unknown>) {
  Object.defineProperty(navigator, "mediaDevices", { configurable: true, value: { getUserMedia } });
}

describe("CheckPage", () => {
  beforeEach(() => {
    vi.spyOn(canvasWork, "open").mockResolvedValue(PICTURE);
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    Reflect.deleteProperty(navigator, "mediaDevices");
  });

  it("is at /check", () => {
    expect(parseRoute("/check")).toEqual({ name: "check" });
    expect(parseRoute("/check/")).toEqual({ name: "check" });
  });

  it("shows the ways to give it a photo", () => {
    open();
    expect(screen.getByRole("heading", { level: 1, name: "Check a photo for a scam" })).toBeInTheDocument();
    expect(screen.getByText("Your photo is checked and then thrown away. It is not saved.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Use the camera" })).toBeEnabled();
    expect(fileBox()).toHaveAttribute("accept", "image/jpeg,image/png,image/webp");
    expect(screen.getByRole("button", { name: "A listing" })).toBeEnabled();
  });

  it("shows the result for a chosen photo, with focus on it", async () => {
    const send = vi.spyOn(api, "checkPhoto");
    const { user, container } = open();
    await user.upload(fileBox(), photo());
    expect(screen.getByRole("status")).toHaveTextContent("Reading the photo…");
    expect(fileBox()).toBeDisabled();

    expect(await resultHeading()).toHaveFocus();
    expect(send).toHaveBeenCalledWith({ image: "QUJD", mime_type: "image/jpeg", qr_links: [] });
    expect(screen.getByRole("img")).toHaveAttribute("src", "data:image/jpeg;base64,QUJD");
    expect(container.querySelectorAll("rect")).toHaveLength(3);
    expect(container.querySelector("[style]")).toBeNull();

    const signs = within(screen.getByRole("region", { name: "What we noticed" })).getAllByRole("listitem");
    expect(signs).toHaveLength(3);
    expect(signs[0]).toHaveTextContent("It asks to be paid with gift cards.");
    expect(signs[0]).toHaveTextContent("“Pay today with gift cards”");
    expect(signs[0]).toHaveTextContent("Kinsign check");
    expect(signs[2]).toHaveTextContent("Gemini’s reading");

    expect(screen.getByRole("region", { name: "Links in the photo" })).toHaveTextContent(
      "Looks like hudsonpower.example but is not.",
    );
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    expect(screen.getByRole("region", { name: "What to do" })).toHaveTextContent("Ask someone you trust");
    expect(screen.getByText("The words Gemini read").closest("details")).not.toHaveAttribute("open");

    await user.click(screen.getByRole("button", { name: "Check another photo" }));
    expect(screen.getByRole("button", { name: "Use the camera" })).toHaveFocus();
    expect(screen.queryByRole("img")).not.toBeInTheDocument();
  });

  it("says when only the QR code could be checked", async () => {
    vi.spyOn(api, "checkPhoto").mockResolvedValue({ ...SAMPLE_PHOTO_CHECK, gemini_read_it: false, text_read: "" });
    const { user } = open();
    await user.upload(fileBox(), photo());
    expect(await screen.findByText(/Only the address in the QR code could be checked/)).toBeInTheDocument();
    expect(screen.queryByText("The words Gemini read")).not.toBeInTheDocument();
  });

  it("shows the server's words when refused, and can try again", async () => {
    vi.spyOn(api, "checkPhoto").mockRejectedValue(new ApiError(429, "The limit for today has been reached."));
    const { user } = open();
    await user.upload(fileBox(), photo());
    expect(await screen.findByRole("alert")).toHaveTextContent("The limit for today has been reached.");
    expect(fileBox()).toBeEnabled();
  });

  it("loads an example", async () => {
    const fetched = vi.fn(async () => ({ ok: true, blob: async () => photo() }));
    vi.stubGlobal("fetch", fetched);
    const { user } = open();
    await user.click(screen.getByRole("button", { name: "A text message" }));
    expect(await resultHeading()).toBeInTheDocument();
    expect(fetched).toHaveBeenCalledWith("/samples/photo-text.jpg", { credentials: "same-origin" });
  });

  it("says so when an example is not a picture", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, blob: async () => new Blob(["<html>"], { type: "text/html" }) })));
    const { user } = open();
    await user.click(screen.getByRole("button", { name: "A letter" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("That example could not be loaded.");
    expect(canvasWork.open).not.toHaveBeenCalled();
  });

  it("keeps the upload working when the camera is refused", async () => {
    camera(() => Promise.reject(new DOMException("no", "NotAllowedError")));
    const { user } = open();
    await user.click(screen.getByRole("button", { name: "Use the camera" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The camera could not be used.");
    expect(fileBox()).toBeEnabled();
    await user.upload(fileBox(), photo());
    expect(await resultHeading()).toBeInTheDocument();
  });

  it("says the same when there is no camera at all", async () => {
    const { user } = open();
    await user.click(screen.getByRole("button", { name: "Use the camera" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The camera could not be used.");
  });

  it("captures a frame and turns the camera off", async () => {
    const stop = vi.fn();
    const ask = vi.fn(async () => ({ getTracks: () => [{ stop }] }));
    camera(ask);
    const frame = vi.spyOn(canvasWork, "frame").mockReturnValue(PICTURE);
    const { user } = open();
    await user.click(screen.getByRole("button", { name: "Use the camera" }));
    expect(ask).toHaveBeenCalledWith({ video: { facingMode: { ideal: "environment" } }, audio: false });
    await user.click(await screen.findByRole("button", { name: "Check this" }));
    expect(await resultHeading()).toBeInTheDocument();
    expect(frame).toHaveBeenCalledTimes(1);
    expect(stop).toHaveBeenCalled();
  });

  it("keeps the focus on the camera controls", async () => {
    camera(async () => ({ getTracks: () => [{ stop: vi.fn() }] }));
    const { user } = open();
    await user.click(screen.getByRole("button", { name: "Use the camera" }));
    expect(await screen.findByRole("button", { name: "Check this" })).toHaveFocus();
    await user.click(screen.getByRole("button", { name: "Stop the camera" }));
    expect(screen.getByRole("button", { name: "Use the camera" })).toHaveFocus();
  });

  it("turns the camera off when leaving the page", async () => {
    const stop = vi.fn();
    camera(async () => ({ getTracks: () => [{ stop }] }));
    const { user, unmount } = open();
    await user.click(screen.getByRole("button", { name: "Use the camera" }));
    await screen.findByRole("button", { name: "Check this" });
    expect(stop).not.toHaveBeenCalled();
    unmount();
    expect(stop).toHaveBeenCalled();
  });

  it("turns off a camera that arrives after leaving", async () => {
    const stop = vi.fn();
    let arrive: (value: unknown) => void = () => {};
    camera(() => new Promise((resolve) => (arrive = resolve)));
    const { unmount } = open();
    fireEvent.click(screen.getByRole("button", { name: "Use the camera" }));
    unmount();
    arrive({ getTracks: () => [{ stop }] });
    await vi.waitFor(() => expect(stop).toHaveBeenCalled());
  });
});
