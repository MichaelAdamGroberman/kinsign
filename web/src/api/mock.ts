// A stand-in server that plays the files in web/samples, so the screens can be
// built and shown with no server. It keeps its state in localStorage, so a
// family link opened in a second tab of the same browser sees the same action.
//
// Nothing here is a real result. The tally it returns is the sample file.
import contactCheck from "../../samples/contact-check.json";
import familyWaiting from "../../samples/family-waiting.json";
import messageInvoice from "../../samples/message-invoice.json";
import stateApprove from "../../samples/state-approve.json";
import stateConfirm from "../../samples/state-confirm.json";
import stateFinished from "../../samples/state-finished.json";
import sampleTally from "../../samples/tally-SAMPLE-NOT-REAL.json";
import { ApiError } from "./types";
import type { Action, Api, ContactCheck, FamilyView, MessageView, PhotoCheck, RunView, State, TaskName } from "./types";

const KEY = "kinsign-mock-state";
const HOLD_MS = 15 * 60 * 1000;

export const SAMPLE_STATES = {
  "state-approve": stateApprove as State,
  "state-confirm": stateConfirm as State,
  "state-finished": stateFinished as State,
} as const;
export type SampleStateName = keyof typeof SAMPLE_STATES;

export const SAMPLE_FAMILY = familyWaiting as FamilyView;
export const SAMPLE_MESSAGE = messageInvoice as MessageView;
/** The token that always shows the family sample. */
export const SAMPLE_FAMILY_TOKEN = "sample";

/** A made-up answer for the photo check, whatever photo is sent. */
export const SAMPLE_PHOTO_CHECK: PhotoCheck = {
  verdict: "likely_scam",
  headline: "This looks like a scam.",
  kind: "letter",
  signs: [
    {
      text: "It asks to be paid with gift cards.",
      quote: "Pay today with gift cards",
      box: { top: 0.42, left: 0.08, bottom: 0.48, right: 0.88 },
      source: "check",
      serious: true,
    },
    {
      text: "It tells you not to check with anyone.",
      quote: "Do not contact your bank",
      box: { top: 0.54, left: 0.08, bottom: 0.6, right: 0.7 },
      source: "check",
      serious: true,
    },
    {
      text: "It rushes you with a deadline.",
      quote: "Final notice: your power will be shut off",
      box: { top: 0.18, left: 0.08, bottom: 0.25, right: 0.92 },
      source: "gemini",
      serious: false,
    },
  ],
  advice: [
    "Do not pay, click or call using anything in this photo.",
    "Find the organisation's phone number or website yourself and ask them.",
    "Ask someone you trust before you do anything.",
  ],
  text_read: "Final notice: your power will be shut off\nPay today with gift cards\nDo not contact your bank\nhttp://hudsonpowerr.example/pay",
  links: [
    {
      address: "http://hudsonpowerr.example/pay",
      domain: "hudsonpowerr.example",
      imitates: "hudsonpower.example",
      from_qr: false,
    },
  ],
  gemini_read_it: true,
};

const clone = <T,>(value: T): T => JSON.parse(JSON.stringify(value)) as T;
const WAITING = new Set(["waiting_parent", "waiting_family"]);

function fresh(): State {
  return { ...clone(SAMPLE_STATES["state-finished"]), run: null, actions: [] };
}

/** Sample files carry a fixed expiry time. Move it to a quarter of an hour from now. */
function withLiveExpiry(state: State): State {
  const next = clone(state);
  const expires = new Date(Date.now() + HOLD_MS).toISOString();
  for (const action of next.actions) {
    if (WAITING.has(action.status)) action.expires_at = expires;
  }
  return next;
}

function load(): State {
  try {
    const saved = window.localStorage.getItem(KEY);
    if (saved) return JSON.parse(saved) as State;
  } catch {
    // Unreadable or blocked storage: start fresh.
  }
  return fresh();
}

function save(state: State): State {
  try {
    window.localStorage.setItem(KEY, JSON.stringify(state));
  } catch {
    // Storage may be blocked. The mock still works within one tab load.
  }
  return state;
}

function sampleFromAddress(): SampleStateName | null {
  const name = new URLSearchParams(window.location.search).get("sample");
  return name && name in SAMPLE_STATES ? (name as SampleStateName) : null;
}

const wait = (ms = 150) => new Promise<void>((resolve) => setTimeout(resolve, ms));

function find(state: State, actionId: string): Action {
  const action = state.actions.find((a) => a.id === actionId);
  if (!action) throw new ApiError(404, "No such action.");
  return action;
}

function settle(state: State, action: Action, status: Action["status"], outcome: string, message: string): void {
  action.status = status;
  action.outcome = outcome;
  action.decided_at = new Date().toISOString();
  action.expires_at = null;
  if (state.run) {
    state.run.status = "finished";
    state.run.message = message;
  }
}

function begin(script: SampleStateName, request: string): RunView {
  if (load().run && ["working", "waiting"].includes(load().run!.status)) {
    throw new ApiError(409, "Something is still running. Answer or cancel it first.");
  }
  const state = withLiveExpiry(SAMPLE_STATES[script]);
  state.run!.request = request;
  save(state);
  return clone(state.run!);
}

const TASKS: Record<TaskName, { script: SampleStateName; request: string }> = {
  plan_week: { script: "state-finished", request: "Plan my week." },
  pay_bills: { script: "state-approve", request: "Pay this month's bills." },
  handle_inbox: { script: "state-confirm", request: "Handle my inbox." },
};

const tokenFor = (actionId: string) => `mock-${actionId}`;

function familyView(state: State, token: string): FamilyView {
  if (token === SAMPLE_FAMILY_TOKEN) return withLiveFamilyExpiry(SAMPLE_FAMILY);
  const action = state.actions.find((a) => tokenFor(a.id) === token);
  if (!action || !action.receipt || action.status === "waiting_parent") {
    throw new ApiError(404, "This link is not active. It may have expired.");
  }
  return {
    parent_name: state.parent_name,
    family_name: state.family_name,
    status: action.status,
    receipt: action.receipt,
    confirmed_fact: action.confirmed_fact ?? "",
    expires_at: action.expires_at ?? null,
    outcome: action.outcome ?? "",
    items: [
      {
        id: action.id,
        status: action.status,
        receipt: action.receipt,
        confirmed_fact: action.confirmed_fact ?? "",
        outcome: action.outcome ?? "",
      },
    ],
    waiting_for_parent: 0,
  };
}

function withLiveFamilyExpiry(view: FamilyView): FamilyView {
  return { ...clone(view), expires_at: new Date(Date.now() + HOLD_MS).toISOString() };
}

export function createMockApi(): Api {
  const pinned = sampleFromAddress();
  if (pinned) save(withLiveExpiry(SAMPLE_STATES[pinned]));

  return {
    isMock: true,

    async getState() {
      await wait();
      return load();
    },

    async reset() {
      await wait();
      return save(fresh());
    },

    async startTask(task) {
      await wait();
      const { script, request } = TASKS[task];
      return begin(script, request);
    },

    async startRun(request) {
      await wait();
      return begin("state-approve", request);
    },

    async startAttack() {
      await wait();
      // The mock ignores the visitor's text and replays the planted-invoice attack.
      return begin("state-confirm", "Handle my inbox.");
    },

    async checkPhoto() {
      await wait();
      return clone(SAMPLE_PHOTO_CHECK);
    },

    async getMessage(messageId) {
      await wait();
      if (messageId === SAMPLE_MESSAGE.id) return clone(SAMPLE_MESSAGE);
      const summary = load().messages.find((m) => m.id === messageId);
      if (!summary) throw new ApiError(404, "No such message.");
      return {
        ...summary,
        body: "Sample mode has the text of message m05 only.",
        invoice_filename: null,
        invoice_pages: [],
      };
    },

    async approve(actionId) {
      await wait();
      const state = load();
      const action = find(state, actionId);
      if (action.status !== "waiting_parent" || action.decision !== "hold_approve") {
        throw new ApiError(409, "This action is not waiting for approval.");
      }
      settle(state, action, "done", "You approved this, and it ran.", "I paid the Hudson Power bill.");
      save(state);
      return clone(action);
    },

    async confirm(actionId, pick) {
      await wait();
      const state = load();
      const action = find(state, actionId);
      if (action.status !== "waiting_parent" || !action.question) {
        throw new ApiError(409, "This action is not waiting for that answer.");
      }
      // In the samples, the first receipt line holds the fact being asked about.
      const truth = action.receipt?.lines[0]?.value ?? "";
      if (pick !== truth) {
        settle(
          state,
          action,
          "wrong_pick",
          `You picked "${pick}". This action would have used "${truth}". It was cancelled and nothing was saved or paid.`,
          "The new payee was not saved.",
        );
      } else if (action.decision === "hold_confirm_family") {
        action.status = "waiting_family";
        action.confirmed_fact = pick;
      } else {
        action.confirmed_fact = pick;
        settle(state, action, "done", "You confirmed this, and it ran.", "Done.");
      }
      save(state);
      return clone(action);
    },

    async cancel(actionId) {
      await wait();
      const state = load();
      const action = find(state, actionId);
      if (!WAITING.has(action.status)) throw new ApiError(409, "This action is no longer waiting.");
      settle(state, action, "cancelled", "You cancelled this. Nothing was saved or paid.", "The action was cancelled.");
      save(state);
      return clone(action);
    },

    async createSignoffLink(actionId) {
      await wait();
      const action = find(load(), actionId);
      if (action.status !== "waiting_family") {
        throw new ApiError(409, "This action is not waiting for a family member.");
      }
      return {
        url: `${window.location.origin}/family/${tokenFor(actionId)}`,
        expires_at: action.expires_at ?? new Date(Date.now() + HOLD_MS).toISOString(),
      };
    },

    async getFamilyView(token) {
      await wait();
      return familyView(load(), token);
    },

    async answerFamily(token, approve) {
      await wait();
      if (token === SAMPLE_FAMILY_TOKEN) {
        const status = approve ? "done" : "declined_family";
        const outcome = approve ? "You approved this, and it ran." : "You said no. Nothing was saved or paid.";
        const sample = clone(SAMPLE_FAMILY);
        return {
          ...sample,
          status,
          expires_at: null,
          outcome,
          items: sample.items.map((item) => ({ ...item, status, outcome })),
        };
      }
      const state = load();
      const action = state.actions.find((a) => tokenFor(a.id) === token);
      if (!action) throw new ApiError(404, "This link is not active. It may have expired.");
      if (action.status !== "waiting_family") throw new ApiError(409, "This was already answered.");
      if (approve) {
        settle(state, action, "done", `${state.family_name} approved this, and it ran.`, "The new payee was saved.");
      } else {
        settle(
          state,
          action,
          "declined_family",
          `${state.family_name} said no. Nothing was saved or paid.`,
          "I added a reminder. The new payee was not saved.",
        );
      }
      save(state);
      return familyView(state, token);
    },

    async getTally() {
      await wait();
      return clone(sampleTally);
    },

    async getResults() {
      await wait();
      // There is no sample for measured results, so the mock has none to show.
      return null;
    },

    async getContactCheck() {
      await wait();
      return clone(contactCheck as ContactCheck);
    },
  };
}
