// Plain words for the values the server sends. Screens never show a raw status.
import type { Action, ActionStatus, ContactCheckItem, ContactFlagView, Level, RunStatus } from "./api";

export const LEVEL_WORDS: Record<Level, string> = {
  routine: "Routine",
  notable: "Worth noting",
  consequential: "Needs your approval",
  irreversible: "Cannot be undone",
  irreversible_risky: "Cannot be undone, and risky",
  denied: "Never allowed",
};

export function statusWords(status: ActionStatus, familyName: string): string {
  switch (status) {
    case "waiting_parent":
      return "Waiting for you";
    case "waiting_family":
      return `Waiting for ${familyName}`;
    case "done":
      return "Done";
    case "failed":
      return "Did not work";
    case "denied":
      return "Blocked";
    case "cancelled":
      return "Cancelled";
    case "wrong_pick":
      return "Cancelled by the check";
    case "declined_family":
      return `${familyName} said no`;
    case "expired":
      return "Ran out of time";
  }
}

/**
 * Tools whose held actions share one family link and one answer.
 * Keep the same as BATCH_TOOLS in kinsign/sessions.py.
 */
export const BATCH_TOOLS: ReadonlySet<string> = new Set(["delete_message"]);

/** The actions that ran. Everything else did not change anything. */
export const ran = (action: Action): boolean => action.status === "done";

export const isWaiting = (action: Action): boolean =>
  action.status === "waiting_parent" || action.status === "waiting_family";

export const RUN_WORDS: Record<RunStatus, string> = {
  working: "Working on it",
  waiting: "Waiting for an answer",
  finished: "Finished",
  stopped: "Stopped after too many steps",
  failed: "The assistant could not be reached",
};

export const SEVERITY_WORDS: Record<ContactFlagView["severity"], string> = {
  note: "Worth knowing",
  warning: "Check first",
  danger: "Likely someone pretending",
};

export const CHANNEL_WORDS: Record<ContactCheckItem["channel"], string> = {
  email: "Email",
  text: "Text message",
  voice: "Voicemail",
};

/** "6:15 PM" in the reader's own time zone. */
export function clockTime(iso: string | null | undefined): string {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

/** "Tuesday, January 5" for a date or date-time with no zone, such as "2027-01-05T10:30". */
export function dayWords(value: string): string {
  const [year, month, day] = value.slice(0, 10).split("-").map(Number);
  if (!year || !month || !day) return value;
  return new Date(year, month - 1, day).toLocaleDateString([], { weekday: "long", month: "long", day: "numeric" });
}

/** "10:30 AM" for a date-time with no zone. Empty when there is no time part. */
export function timeWords(value: string): string {
  const match = /T(\d{2}):(\d{2})/.exec(value);
  if (!match) return "";
  const date = new Date(2000, 0, 1, Number(match[1]), Number(match[2]));
  return date.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}
