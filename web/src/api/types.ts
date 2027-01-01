// Short names for the shapes in schema.d.ts, which is generated from ../openapi.json.
import type { components } from "./schema";

type S = components["schemas"];

export type Action = S["Action"];
export type ActionStatus = S["ActionStatus"];
export type AppointmentView = S["AppointmentView"];
export type Attack = S["Attack"];
export type ContactCheck = S["ContactCheck"];
export type ContactCheckItem = S["ContactCheckItem"];
export type ContactFlagView = S["ContactFlagView"];
export type ContactPatternView = S["ContactPatternView"];
export type ContactProfileView = S["ContactProfileView"];
export type Decision = S["Decision"];
export type FactQuestion = S["FactQuestion"];
export type FamilyItem = S["FamilyItem"];
export type FamilyView = S["FamilyView"];
export type Level = S["Level"];
export type MessageSummary = S["MessageSummary"];
export type MessageView = S["MessageView"];
export type OriginView = S["OriginView"];
export type PhotoCheck = S["PhotoCheck"];
export type PhotoCheckRequest = S["PhotoCheckRequest"];
export type PhotoSign = S["PhotoSign"];
export type Receipt = S["Receipt"];
export type ReceiptLine = S["ReceiptLine"];
export type ReminderView = S["ReminderView"];
export type ResultRow = S["ResultRow"];
export type Results = S["Results"];
export type RunStatus = S["RunStatus"];
export type RunView = S["RunView"];
export type ShoppingItemView = S["ShoppingItemView"];
export type SignoffLink = S["SignoffLink"];
export type State = S["State"];
export type Tally = S["Tally"];
export type TaskName = S["StartTask"]["task"];

/** Every call the screens make. The live and mock versions both follow it. */
export interface Api {
  /** True when the answers come from web/samples and not from a server. */
  readonly isMock: boolean;
  getState(): Promise<State>;
  reset(): Promise<State>;
  startTask(task: TaskName): Promise<RunView>;
  startRun(request: string): Promise<RunView>;
  startAttack(attack: Attack): Promise<RunView>;
  checkPhoto(request: PhotoCheckRequest): Promise<PhotoCheck>;
  getMessage(messageId: string): Promise<MessageView>;
  approve(actionId: string): Promise<Action>;
  confirm(actionId: string, pick: string): Promise<Action>;
  cancel(actionId: string): Promise<Action>;
  createSignoffLink(actionId: string): Promise<SignoffLink>;
  getFamilyView(token: string): Promise<FamilyView>;
  /** `actionIds`: the items the page listed. Needed to say yes to more than one at once. */
  answerFamily(token: string, approve: boolean, actionIds?: string[]): Promise<FamilyView>;
  getTally(): Promise<Tally>;
  /** Null when no full run has been measured yet. */
  getResults(): Promise<Results | null>;
  /** Made-up messages checked against the people on file. */
  getContactCheck(): Promise<ContactCheck>;
}

/** A refused request. `message` is plain words that are safe to show. */
export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}
