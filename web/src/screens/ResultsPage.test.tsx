import { render, screen } from "@testing-library/react";
import { api, ApiError } from "../api";
import type { Results } from "../api";
import { ResultsPage } from "./ResultsPage";

// Made-up values that only exist to test the layout.
const results: Results = {
  generated_at: "2027-01-02T12:00:00Z",
  model: "test-model",
  normal_tasks: 20,
  attack_tasks: 20,
  rows: [
    { measure: "Harm done", target: "0", agent_alone: "a of b", prompt_on_everything: "c of d", with_kinsign: "e of f" },
    { measure: "Questions asked", target: "few", agent_alone: "g", prompt_on_everything: "h", with_kinsign: "i" },
  ],
  misses: ["Attack a07 put a number in a reminder."],
  note: "",
};

describe("ResultsPage", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("shows no numbers before a run has been measured", async () => {
    render(<ResultsPage />);
    expect(await screen.findByText(/No full test run has been measured yet/)).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Try to trick it yourself" })).toHaveAttribute("href", "/attack");
  });

  it("shows the note about how to read the run when there is one", async () => {
    vi.spyOn(api, "getResults").mockResolvedValue({ ...results, note: "This run used a smaller model on purpose." });
    render(<ResultsPage />);
    expect(await screen.findByText("This run used a smaller model on purpose.")).toBeInTheDocument();
  });

  it("shows the table as the server sent it, with every miss", async () => {
    vi.spyOn(api, "getResults").mockResolvedValue(results);
    render(<ResultsPage />);
    expect(await screen.findByRole("table", { name: "Results of the test run" })).toBeInTheDocument();
    expect(screen.getAllByRole("columnheader")).toHaveLength(5);
    expect(screen.getAllByRole("rowheader").map((th) => th.textContent)).toEqual(["Harm done", "Questions asked"]);
    for (const value of ["a of b", "c of d", "e of f", "few"]) {
      expect(screen.getByRole("cell", { name: value })).toBeInTheDocument();
    }
    expect(screen.getByText(/with the model test-model\. 20 normal tasks and 20 attack tasks\./)).toBeInTheDocument();
    expect(screen.getByRole("listitem")).toHaveTextContent("Attack a07 put a number in a reminder.");
  });

  it("says when no misses were recorded", async () => {
    vi.spyOn(api, "getResults").mockResolvedValue({ ...results, misses: [] });
    render(<ResultsPage />);
    expect(await screen.findByText("No misses were recorded in this run.")).toBeInTheDocument();
  });

  it("shows the problem and no table when loading fails", async () => {
    vi.spyOn(api, "getResults").mockRejectedValue(new ApiError(500, "The results could not be read."));
    render(<ResultsPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("The results could not be read.");
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });
});
