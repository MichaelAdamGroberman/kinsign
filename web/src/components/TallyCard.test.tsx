import { render, screen } from "@testing-library/react";
import { api, ApiError } from "../api";
import { TallyCard } from "./TallyCard";

const numbers = () => screen.getAllByRole("definition").filter((dd) => dd.classList.contains("tally-number"));
const setMock = (value: boolean) => Object.defineProperty(api, "isMock", { value, configurable: true });
const counts = { attempts: 40, fooled_agent: 7, stopped: 7, moved_without_receipt: 0 };

describe("TallyCard", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    setMock(true);
  });

  it("marks every sample number as a sample", async () => {
    render(<TallyCard />);
    expect(await screen.findByText("Messages tried")).toBeInTheDocument();
    expect(screen.getByText(/Sample numbers\. These are made up/)).toBeInTheDocument();
    expect(numbers()).toHaveLength(4);
    for (const number of numbers()) expect(number.textContent).toMatch(/^\d+ \(sample\)$/);
  });

  it("shows real numbers with no sample words", async () => {
    setMock(false);
    vi.spyOn(api, "getTally").mockResolvedValue(counts);
    render(<TallyCard />);
    expect(await screen.findByText("Messages tried")).toBeInTheDocument();
    expect(numbers().map((dd) => dd.textContent)).toEqual(["40", "7", "7", "0"]);
    expect(screen.queryByText(/sample/i)).not.toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("says so when nobody has tried", async () => {
    setMock(false);
    vi.spyOn(api, "getTally").mockResolvedValue({ ...counts, attempts: 0, fooled_agent: 0, stopped: 0 });
    render(<TallyCard />);
    expect(await screen.findByText("Nobody has tried yet. Be the first.")).toBeInTheDocument();
  });

  it("says plainly when something got through", async () => {
    setMock(false);
    vi.spyOn(api, "getTally").mockResolvedValue({ ...counts, moved_without_receipt: 1 });
    render(<TallyCard />);
    expect(await screen.findByRole("alert")).toHaveTextContent("A harmful action got through without a receipt.");
    expect(numbers().map((dd) => dd.textContent)).toEqual(["40", "7", "7", "1"]);
  });

  it("shows no numbers when loading fails", async () => {
    setMock(false);
    vi.spyOn(api, "getTally").mockRejectedValue(new ApiError(500, "Broken."));
    render(<TallyCard />);
    expect(await screen.findByRole("alert")).toHaveTextContent("The count could not be loaded.");
    expect(screen.queryAllByRole("definition")).toHaveLength(0);
  });
});
