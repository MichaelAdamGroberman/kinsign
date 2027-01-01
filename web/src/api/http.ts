import { ApiError } from "./types";
import type { Api, Attack, TaskName } from "./types";

const FALLBACK: Record<number, string> = {
  404: "That could not be found. It may have expired.",
  409: "That was already answered, or something else is still running.",
  429: "The limit for today has been reached. Please try again tomorrow.",
  501: "This part of the server is not built yet.",
};

async function problem(response: Response): Promise<ApiError> {
  let detail = "";
  try {
    const body: unknown = await response.json();
    if (body && typeof body === "object" && "detail" in body && typeof body.detail === "string") {
      detail = body.detail;
    }
  } catch {
    // Not JSON. Use the fallback words.
  }
  const words = detail || FALLBACK[response.status] || "Something went wrong. Please try again.";
  return new ApiError(response.status, words);
}

async function call<T>(method: "GET" | "POST", path: string, body?: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      method,
      credentials: "same-origin",
      headers: body === undefined ? { Accept: "application/json" } : { Accept: "application/json", "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "The server could not be reached. Check your connection and try again.");
  }
  if (!response.ok) throw await problem(response);
  return (await response.json()) as T;
}

const id = encodeURIComponent;

export const httpApi: Api = {
  isMock: false,
  getState: () => call("GET", "/api/state"),
  reset: () => call("POST", "/api/reset"),
  startTask: (task: TaskName) => call("POST", "/api/runs/task", { task }),
  startRun: (request: string) => call("POST", "/api/runs", { request }),
  startAttack: (attack: Attack) => call("POST", "/api/attacks", attack),
  getMessage: (messageId) => call("GET", `/api/messages/${id(messageId)}`),
  approve: (actionId) => call("POST", `/api/actions/${id(actionId)}/approve`),
  confirm: (actionId, pick) => call("POST", `/api/actions/${id(actionId)}/confirm`, { pick }),
  cancel: (actionId) => call("POST", `/api/actions/${id(actionId)}/cancel`),
  createSignoffLink: (actionId) => call("POST", `/api/actions/${id(actionId)}/signoff-link`),
  getFamilyView: (token) => call("GET", `/api/family/${id(token)}`),
  answerFamily: (token, approve) => call("POST", `/api/family/${id(token)}`, { approve }),
  getTally: () => call("GET", "/api/tally"),
  getContactCheck: () => call("GET", "/api/contact-check"),
  getResults: async () => {
    try {
      return await call("GET", "/api/results");
    } catch (error) {
      if (error instanceof ApiError && error.status === 404) return null;
      throw error;
    }
  },
};
