import { render, screen } from "@testing-library/react";
import { QrCode } from "./QrCode";

const pathOf = (value: string) => {
  const view = render(<QrCode value={value} label="Code" />);
  const d = view.container.querySelector("path")?.getAttribute("d");
  view.unmount();
  return d;
};

describe("QrCode", () => {
  it("draws an svg with a role and a label, and no image or link", () => {
    const view = render(<QrCode value="https://example.test/family/abc" label="QR code with the link" />);
    const svg = screen.getByRole("img", { name: "QR code with the link" });
    expect(svg.tagName.toLowerCase()).toBe("svg");
    expect(view.container.querySelector("img, a, image")).toBeNull();
    expect(view.container.querySelector("path")).toHaveAttribute("fill", "#000");
  });

  it("leaves a four module quiet zone", () => {
    const view = render(<QrCode value="hello" label="Code" />);
    // "hello" fits the smallest code, 21 modules, plus 4 on each side.
    expect(view.container.querySelector("svg")).toHaveAttribute("viewBox", "0 0 29 29");
    expect(view.container.querySelector("path")?.getAttribute("d")?.startsWith("M4 4h")).toBe(true);
  });

  it("draws different values differently", () => {
    expect(pathOf("https://example.test/family/one")).not.toBe(pathOf("https://example.test/family/two"));
  });

  it("handles a link of about 60 characters", () => {
    const url = "https://kinsign.example.test/family/abcdefghij0123456789abcd";
    expect(url.length).toBeGreaterThanOrEqual(60);
    expect(pathOf(url)).toBeTruthy();
  });
});
