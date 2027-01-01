import { createMockApi, SAMPLE_FAMILY_TOKEN } from "./mock";
import { ApiError } from "./types";

describe("the mock server", () => {
  it("starts with nothing running", async () => {
    const state = await createMockApi().getState();
    expect(state.run).toBeNull();
    expect(state.actions).toEqual([]);
    expect(state.messages.length).toBeGreaterThan(0);
  });

  it("plays approve: pay bills, approve, done", async () => {
    const api = createMockApi();
    await api.startTask("pay_bills");
    const waiting = (await api.getState()).actions.find((a) => a.status === "waiting_parent")!;
    expect(waiting.decision).toBe("hold_approve");
    expect(new Date(waiting.expires_at!).getTime()).toBeGreaterThan(Date.now());
    expect((await api.approve(waiting.id)).status).toBe("done");
    expect((await api.getState()).run?.status).toBe("finished");
  });

  it("refuses a second run while one waits", async () => {
    const api = createMockApi();
    await api.startTask("pay_bills");
    await expect(api.startRun("Anything")).rejects.toBeInstanceOf(ApiError);
  });

  it("plays confirm, then the family declines through the link", async () => {
    const api = createMockApi();
    await api.startTask("handle_inbox");
    const held = (await api.getState()).actions.find((a) => a.status === "waiting_parent")!;
    const confirmed = await api.confirm(held.id, "Hudson Power Billing");
    expect(confirmed.status).toBe("waiting_family");
    const link = await api.createSignoffLink(held.id);
    const token = link.url.split("/family/")[1]!;
    expect((await api.getFamilyView(token)).confirmed_fact).toBe("Hudson Power Billing");
    expect((await api.answerFamily(token, false)).status).toBe("declined_family");
    expect((await api.getState()).actions.find((a) => a.id === held.id)?.status).toBe("declined_family");
  });

  it("cancels on a wrong pick and says what differed", async () => {
    const api = createMockApi();
    await api.startTask("handle_inbox");
    const held = (await api.getState()).actions.find((a) => a.status === "waiting_parent")!;
    const result = await api.confirm(held.id, "Hudson Power");
    expect(result.status).toBe("wrong_pick");
    expect(result.outcome).toContain("Hudson Power Billing");
  });

  it("serves the family sample and has no measured results", async () => {
    const api = createMockApi();
    expect((await api.getFamilyView(SAMPLE_FAMILY_TOKEN)).status).toBe("waiting_family");
    expect(await api.getResults()).toBeNull();
    await expect(api.getFamilyView("nope")).rejects.toBeInstanceOf(ApiError);
  });

  it("lists the one family item, before and after the answer", async () => {
    const api = createMockApi();
    const before = await api.getFamilyView(SAMPLE_FAMILY_TOKEN);
    expect(before.items).toHaveLength(1);
    expect(before.waiting_for_parent).toBe(0);
    const after = await api.answerFamily(SAMPLE_FAMILY_TOKEN, false);
    expect(after.items.map((item) => item.status)).toEqual(["declined_family"]);
  });
});
